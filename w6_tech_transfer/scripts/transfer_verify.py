#!/usr/bin/env python3
"""Stage 4: Independent 4-Pillar Quality, Fidelity, Calibration, Traceability &
Harbor Contract Verifier (读得懂 / 留得住 / 说得准 / 接得住).

Audits the generated target manuscript, locked_glossary.json,
paragraph_traceability.json, change_log.json, and result.json back against
source_ledger.json, case_brief.json, and transfer_plan.json.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_RESOURCES_DIR = SCRIPT_DIR.parent / "resources"

# Reuse compatible regex patterns (kept self-contained so script works standalone)
UNIT_PATTERN = (
    r"(?:"
    r"%|‰|ppm|ppb|ppt|"
    r"kWh/kg|Wh/kg|mAh/g|mAh\s*g-1|mAh·g-1|mA/cm2|mA/cm²|A/g|mW/cm2|mW/cm²|"
    r"W/mK|W/m·K|J/g|kJ/mol|kcal/mol|eV|meV|keV|MeV|GeV|"
    r"GPa|MPa|kPa|Pa|bar|mbar|atm|mmHg|Torr|"
    r"kg|g|mg|μg|ug|ng|pg|t|吨|千克|克|毫克|微克|"
    r"km|m|cm|mm|μm|um|nm|pm|Å|公里|千米|米|厘米|毫米|微米|纳米|"
    r"mL|ml|L|μL|uL|nL|cm3|cm³|m3|m³|升|毫升|微升|"
    r"mol/L|mmol/L|μmol/L|umol/L|M|mM|μM|uM|nM|pM|mg/mL|mg/L|μg/mL|ug/mL|g/L|wt%|vol%|at%|mol%|"
    r"GHz|MHz|kHz|Hz|THz|"
    r"ms|μs|us|ns|ps|fs|s|sec|min|h|hr|hrs|d|days?|weeks?|months?|years?|yr|yrs|秒|毫秒|分钟|小时|天|周|月|年|"
    r"℃|°C|°F|K|"
    r"V|mV|kV|A|mA|μA|uA|Ω|ohm|kΩ|MΩ|S/cm|mS/cm|F/g|mF/cm2|"
    r"dB|dBm|cd/m2|lm/W|lux|"
    r"Mbps|Gbps|Tbps|GB|MB|KB|TB|FLOPs|TOPS|FPS|"
    r"cycles?|epochs?|steps?|iterations?|runs?|次循环|次充放电循环|圈|"
    r"fold|-fold|times|倍|个百分点|百分点|"
    r"例|名患者|例患者|名受试者|名|份样本|个样本|只小鼠|只大鼠|次独立重复|组|次|批|万元|亿元|美元"
    r")"
)

METRIC_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?P<prefix>[<>≤≥~≈±]?\s*)"
    r"(?P<val>-?\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?P<range_or_pm>\s*(?:±|\+/-|\+\/-|to|–|—|-|~|至)\s*-?\d+(?:,\d{3})*(?:\.\d+)?)?"
    r"\s*(?P<unit>" + UNIT_PATTERN + r")(?![A-Za-z0-9_])",
    re.UNICODE,
)

SAMPLE_SIZE_RE = re.compile(
    r"(?:"
    r"\b[nN]\s*=\s*(?P<n1>\d+(?:,\d{3})*)"
    r"|(?P<n2>\d+(?:,\d{3})*)\s*(?:patients|participants|subjects|samples|mice|rats|cells|animals|replicates|trials|cases|specimens|cohorts|centers|sites)"
    r"|(?P<n3>\d+(?:,\d{3})*)\s*(?:例患者|例|名受试者|名患者|份样本|个样本|只小鼠|只大鼠|次独立重复|组实验|个中心)"
    r")",
    re.IGNORECASE,
)

FIG_TABLE_RE = re.compile(
    r"(?:"
    r"\b(?:Supplementary\s+|Extended\s+Data\s+)?(?P<kind_en>Figs?\.?|Figures?|Tables?|Tabs?\.?|Schemes?|Equations?|Eqs?\.?)\s*(?P<num_en>S?\d+[a-zA-Z]?)"
    r"|(?P<kind_zh>附图|附表|补充图|补充表|图|表|公式)\s*(?P<num_zh>S?\d+[a-zA-Z]?)"
    r")",
    re.IGNORECASE,
)

CITATION_RE = re.compile(
    r"(?:"
    r"\[\s*\d+(?:\s*[-–—,]\s*\d+)*\s*\]"
    r"|\([A-Z][A-Za-z\-]+(?:\s+et\s+al\.?)?,?\s*(?:19|20)\d{2}[a-z]?\)"
    r"|10\.\d{4,9}/[-._;()/:A-Za-z0-9]+"
    r")"
)

STANDALONE_ACRONYM_RE = re.compile(
    r"(?<![A-Za-z0-9])([A-Z]{2,8}(?:-[A-Z0-9]{1,5})?)(?![A-Za-z0-9])"
)

COMMON_UPPER_STOPWORDS = {
    "A", "I", "IN", "ON", "TO", "OF", "IS", "IT", "AT", "BY", "OR", "AS", "AN",
    "IF", "WE", "NO", "DO", "SO", "UP", "BE", "HE", "ME", "MY", "THE", "AND",
    "FOR", "ARE", "BUT", "NOT", "YOU", "ALL", "CAN", "HER", "WAS", "ONE", "OUR",
    "OUT", "HAS", "HAD", "MAY", "NEW", "NOW", "OLD", "SEE", "TWO", "WAY", "ITS",
    "USE", "FIG", "TAB", "REF", "VOL", "PP", "ET", "AL", "VS", "ID", "OK", "II",
    "III", "IV", "VI", "VII", "VIII", "IX", "XI", "XII", "EG", "IE", "CI", "SD",
    "SE", "HR", "RR", "PR", "DF", "NS", "NA", "ND", "NOTE", "DATA", "TEST",
    "TASK", "CASE", "STEP", "PART", "TYPE", "ITEM", "UNIT", "TEXT", "FILE", "LINE",
    "PAGE", "PARA", "TODO", "TBD", "JSON", "YAML", "HTML", "HTTP", "HTTPS",
    "CONFIDENTIAL", "HOLD", "UNPUBLISHED", "MISSING", "CITATION", "SOURCE",
    "CONTRADICTION", "HUMAN", "CONFIRM", "LENGTH", "GENRE", "CONFLICT", "UNREADABLE",
    "P0", "P1", "P2", "L1", "L2", "L3", "L4", "L5", "KPI", "SOTA",
}

NEGATION_BEFORE_EN_RE = re.compile(
    r"(?:not|never|cannot|can't|does\s+not|do\s+not|did\s+not|fails?\s+to|"
    r"insufficient\s+to|unable\s+to|without|no\s+evidence\s+that|far\s+from|not\s+yet|"
    r"not\s+prove\s+that|not\s+establish\s+that|not\s+demonstrate\s+that)\b"
    r"(?:[^.!?;:\n]{0,80})$",
    re.I,
)
NEGATION_BEFORE_ZH_RE = re.compile(
    r"(?:并不|并非|不能|尚未|还未|未能|不足以|无法|不代表|不意味着|没有|不构成|尚不能|不可|不要|切勿|尚未能|未|非)[^。！？；\n]{0,24}$"
)

OUTLINE_OR_PLACEHOLDER_PATTERNS = [
    (r"\[PENDING_STAGE3_DRAFT[^\]]*\]", "Unresolved Stage-2 checkpoint placeholder"),
    (r"\[NEEDS_EXPANSION:[^\]]+\]", "Unresolved glossary acronym expansion placeholder"),
    (r"\b(?:TODO|TBD|FIXME)\b", "Unresolved TODO/TBD marker"),
    (r"\[(?:INSERT|FILL\s+IN|PLACEHOLDER)[^\]]*\]", "Unresolved template placeholder"),
    (r"(?:【待填写】|\[待填写\]|\[此处填写[^\]]*\])", "Unresolved Chinese placeholder"),
    (r"^(?:#+\s*)?(?:写作建议|改写建议|写作提纲|改写提纲|Writing\s+Outline|Suggested\s+Outline)\s*$", "Advice/outline-only heading detected instead of finished manuscript"),
]

RAW_LATEX_RE = re.compile(r"\$\$[^$]+\$\$|\$[^$\n]{3,}\$|\\frac\{|\\sum_|\\int_|\\begin\{equation\}")


def load_json(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def normalize_unit(unit: str) -> str:
    u = unit.strip().lower().replace(" ", "")
    mapping = {
        "%": "pct",
        "个百分点": "pct_pt",
        "百分点": "pct_pt",
        "℃": "deg_c",
        "°c": "deg_c",
        "°f": "deg_f",
        "μm": "um",
        "微米": "um",
        "纳米": "nm",
        "毫米": "mm",
        "厘米": "cm",
        "米": "m",
        "千米": "km",
        "公里": "km",
        "μg": "ug",
        "微克": "ug",
        "毫克": "mg",
        "克": "g",
        "千克": "kg",
        "吨": "t",
        "μl": "ul",
        "微升": "ul",
        "毫升": "ml",
        "升": "l",
        "ma/cm²": "ma/cm2",
        "mw/cm²": "mw/cm2",
        "mahg-1": "mah/g",
        "mah·g-1": "mah/g",
        "cm³": "cm3",
        "m³": "m3",
        "秒": "s",
        "sec": "s",
        "毫秒": "ms",
        "分钟": "min",
        "小时": "h",
        "hr": "h",
        "hrs": "h",
        "天": "day",
        "d": "day",
        "days": "day",
        "周": "week",
        "weeks": "week",
        "月": "month",
        "months": "month",
        "年": "year",
        "yr": "year",
        "yrs": "year",
        "years": "year",
        "fold": "fold",
        "-fold": "fold",
        "times": "fold",
        "x": "fold",
        "×": "fold",
        "倍": "fold",
        "cycle": "cycle",
        "cycles": "cycle",
        "次循环": "cycle",
        "次充放电循环": "cycle",
        "圈": "cycle",
        "epoch": "epoch",
        "epochs": "epoch",
        "step": "step",
        "steps": "step",
        "iteration": "iter",
        "iterations": "iter",
        "run": "run",
        "runs": "run",
        "例": "count",
        "例患者": "count",
        "名患者": "count",
        "名受试者": "count",
        "名": "count",
        "人": "count",
        "份样本": "count",
        "个样本": "count",
        "只小鼠": "count",
        "只大鼠": "count",
        "只": "count",
        "次独立重复": "count",
        "组": "count",
        "次": "count",
        "samples": "count",
        "patients": "count",
        "participants": "count",
        "subjects": "count",
        "mice": "count",
        "rats": "count",
        "replicates": "count",
    }
    return mapping.get(u, u)


def normalize_fig_table_ref(raw_ref: str) -> Optional[Tuple[str, str]]:
    m = FIG_TABLE_RE.search(raw_ref)
    if not m:
        return None
    if m.group("kind_en"):
        k = m.group("kind_en").lower()
        num = m.group("num_en").lower()
        if k.startswith("fig"):
            kind = "fig"
        elif k.startswith("tab"):
            kind = "table"
        elif k.startswith("eq"):
            kind = "eq"
        else:
            kind = "scheme"
        return kind, num
    k = m.group("kind_zh")
    num = m.group("num_zh").lower()
    if "图" in k:
        kind = "fig"
    elif "表" in k:
        kind = "table"
    else:
        kind = "eq"
    return kind, num


def parse_float_safe(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        return float(str(val).replace(",", "").strip())
    except ValueError:
        return None


def extract_body_paragraphs(manuscript: str) -> List[str]:
    """Extract substantive body paragraphs (excluding headings, horizontal rules, and blank lines)."""
    lines = manuscript.replace("\r\n", "\n").split("\n")
    paras: List[str] = []
    buf: List[str] = []

    def flush() -> None:
        if not buf:
            return
        joined = "\n".join(buf).strip()
        buf.clear()
        if not joined:
            return
        if re.fullmatch(r"[-*_]{3,}", joined):
            return
        # Exclude pure metadata front lines like "> Case ID: ..." if ultra-short
        if len(joined) >= 8:
            paras.append(joined)

    for ln in lines:
        s = ln.strip()
        if not s:
            flush()
            continue
        if s.startswith("#") or re.fullmatch(r"[-*_]{3,}", s):
            flush()
            continue
        buf.append(ln.rstrip())
    flush()
    return paras


def measure_length(manuscript: str, unit: str) -> int:
    # Strip markdown formatting characters & honor tags when measuring readable length
    cleaned = re.sub(r"```.*?```", "", manuscript, flags=re.S)
    cleaned = re.sub(r"^#+\s*", "", cleaned, flags=re.M)
    cleaned = re.sub(r"[*_`>|]", " ", cleaned)
    if unit == "zh_chars":
        zh = len(re.findall(r"[\u4e00-\u9fff]", cleaned))
        # Count numeric/English tokens modestly as 1 char-equivalent each
        en_num = len(re.findall(r"\b[A-Za-z0-9.%+-]+\b", cleaned))
        return zh + en_num
    return len(re.findall(r"\b[A-Za-z0-9]+(?:[-'.][A-Za-z0-9]+)*\b", cleaned))


def is_negated(text: str, start_idx: int) -> bool:
    prefix = text[max(0, start_idx - 95) : start_idx]
    return bool(NEGATION_BEFORE_EN_RE.search(prefix) or NEGATION_BEFORE_ZH_RE.search(prefix))


def is_acronym_expanded_at_first_use(manuscript: str, acr: str) -> bool:
    """Check whether technical acronym `acr` is expanded on or right around its first occurrence."""
    m = re.search(rf"(?<![A-Za-z0-9]){re.escape(acr)}(?![A-Za-z0-9])", manuscript)
    if not m:
        return True
    pos = m.start()
    window_before = manuscript[max(0, pos - 90) : pos]
    window_after = manuscript[m.end() : min(len(manuscript), m.end() + 90)]

    # Pattern 1: "Full Name (ACR)" or "中文全称（ACR）" or "中文全称（ACR，English Name）"
    if re.search(r"(?:[\u4e00-\u9fff0-9A-Za-z\-]{2,}[\u4e00-\u9fff]|[A-Za-z]{3,}[A-Za-z0-9\-]*(?:\s+[A-Za-z0-9\-]{1,}){1,})\s*[（(]\s*$", window_before):
        return True
    # Pattern 2: "ACR (Full Name)" or "ACR（中文全称）" or "ACR，即中文全称"
    if re.search(r"^\s*[（(]\s*(?:[\u4e00-\u9fff0-9A-Za-z\-]{2,}[\u4e00-\u9fff]|[A-Za-z]{3,}[A-Za-z0-9\-]*\s+[A-Za-z0-9\-]{1,})", window_after):
        return True
    if re.search(r"^\s*[，,]\s*(?:即|全称(?:为)?|也就是)\s*[\u4e00-\u9fffA-Za-z0-9]{2,}", window_after):
        return True
    # Pattern 3: "(Full Name, ACR)"
    if re.search(r"[（(]\s*(?:[\u4e00-\u9fff0-9A-Za-z\-]{2,}[\u4e00-\u9fff]|[A-Za-z]{3,}[A-Za-z0-9\-]*(?:\s+[A-Za-z0-9\-]{1,}){1,})\s*[,，]\s*$", window_before):
        return True
    return False


def render_traceability_md(trace_obj: Dict[str, Any]) -> str:
    lines = [
        "# Paragraph-Level Source-to-Target Traceability Map",
        "",
        f"- **Case ID**: `{trace_obj.get('case_id', '')}`",
        "",
        "| Paragraph | Section | Source Locators | Retained Fact IDs | Epistemic (Src -> Tgt) | Action | Author Confirm | Notes |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for p in trace_obj.get("paragraphs", []):
        locs = ", ".join(f"`{x}`" for x in (p.get("source_locators") or [])) or "—"
        fids = ", ".join(f"`{x}`" for x in (p.get("retained_fact_ids") or [])) or "—"
        epi = f"`{p.get('epistemic_level_source', '?')}` -> `{p.get('epistemic_level_target', '?')}`"
        lines.append(
            f"| `{p.get('paragraph_id', '')}` | {str(p.get('heading', p.get('section_id', ''))).replace('|', '/')} | "
            f"{locs} | {fids} | {epi} | `{p.get('transformation_action', '')}` | "
            f"`{bool(p.get('needs_author_confirm'))}` | {str(p.get('author_notes', '')).replace('|', '/')} |"
        )
    lines.append("")
    return "\n".join(lines)


def render_changelog_md(chg_obj: Dict[str, Any]) -> str:
    lines = [
        "# Structured Change Log with Rationale",
        "",
        f"- **Case ID**: `{chg_obj.get('case_id', '')}`",
        "",
        "| Change ID | Source Locator | Target Para | Priority Tier | Action | What Changed | Rationale | Needs Author Confirm |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for c in chg_obj.get("changes", []):
        lines.append(
            f"| `{c.get('change_id', '')}` | `{c.get('source_locator', '')}` | "
            f"`{c.get('target_paragraph', '')}` | `{c.get('priority_tier', '')}` | "
            f"`{c.get('action', '')}` | {str(c.get('what_changed', '')).replace('|', '/')} | "
            f"{str(c.get('rationale', '')).replace('|', '/')} | `{bool(c.get('needs_author_confirm'))}` |"
        )
    if not chg_obj.get("changes"):
        lines.append("| — | — | — | — | — | No deletions or modifications logged | — | `false` |")
    lines.append("")
    return "\n".join(lines)


def run_verify(
    manuscript_path: Path,
    brief_path: Path,
    ledger_path: Path,
    plan_path: Path,
    glossary_path: Path,
    trace_path: Path,
    changelog_path: Path,
    result_path: Path,
    resources_dir: Path,
    output_report: Optional[Path],
    strict: bool,
    export_reports: bool,
) -> Dict[str, Any]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    gates: Dict[str, str] = {}

    def add_err(gate: str, code: str, message: str, snippet: str = "") -> None:
        errors.append({"gate": gate, "code": code, "message": message, "snippet": snippet[:200]})

    def add_warn(gate: str, code: str, message: str, snippet: str = "") -> None:
        warnings.append({"gate": gate, "code": code, "message": message, "snippet": snippet[:200]})

    brief = load_json(brief_path)
    ledger = load_json(ledger_path)
    plan = load_json(plan_path)
    genre_profiles = load_json(resources_dir / "genre_profiles.json")
    ladder = load_json(resources_dir / "claim_calibration_ladder.json")
    universal_allowlist = set(genre_profiles.get("universal_acronym_allowlist", []))

    # Load deliverable artifacts safely
    manuscript = ""
    if manuscript_path.is_file():
        manuscript = manuscript_path.read_text(encoding="utf-8")
    else:
        add_err("completeness", "MISSING_MANUSCRIPT", f"Target manuscript file not found: {manuscript_path}")

    glossary = load_json(glossary_path) if glossary_path.is_file() else {"entries": []}
    if not glossary_path.is_file():
        add_err("terminology", "MISSING_GLOSSARY", f"Missing locked glossary file: {glossary_path}")

    trace_obj = load_json(trace_path) if trace_path.is_file() else {"paragraphs": []}
    if not trace_path.is_file():
        add_err("traceability", "MISSING_TRACEABILITY", f"Missing paragraph traceability file: {trace_path}")

    changelog_obj = load_json(changelog_path) if changelog_path.is_file() else {"changes": []}
    if not changelog_path.is_file():
        add_err("traceability", "MISSING_CHANGELOG", f"Missing change log file: {changelog_path}")

    result_obj: Dict[str, Any] = {}
    if result_path.is_file():
        try:
            result_obj = load_json(result_path)
        except Exception as exc:
            add_err("contract", "INVALID_RESULT_JSON", f"result.json is not valid JSON: {exc}")
    else:
        add_err("contract", "MISSING_RESULT_JSON", f"Missing Harbor result.json: {result_path}")

    # =========================================================================
    # GATE 1: Deliverable Completeness, Non-Outline & Length Compliance
    # =========================================================================
    g1_err_before = len(errors)
    body_paras = extract_body_paragraphs(manuscript)
    if len(body_paras) < 2:
        add_err(
            "completeness",
            "INSUFFICIENT_BODY",
            f"Target manuscript has only {len(body_paras)} substantive paragraphs; expected a complete usable translational deliverable.",
        )

    for pat, desc in OUTLINE_OR_PLACEHOLDER_PATTERNS:
        m = re.search(pat, manuscript, re.M | re.I)
        if m:
            add_err("completeness", "PLACEHOLDER_OR_OUTLINE", f"{desc}: '{m.group(0)}'", m.group(0))

    lb = plan.get("length_budget", {})
    length_unit = lb.get("unit", "zh_chars")
    measured_len = measure_length(manuscript, length_unit)
    has_len_conflict = any(a["code"] == "LENGTH_GENRE_CONFLICT" for a in ledger.get("anomalies", []))
    uncertainty_blob = json.dumps(result_obj.get("uncertainty", []), ensure_ascii=False)
    len_conflict_disclosed = "LENGTH_GENRE_CONFLICT" in uncertainty_blob or "LENGTH_GENRE_CONFLICT" in manuscript

    if lb.get("max") and measured_len > lb["max"]:
        over_ratio = (measured_len - lb["max"]) / max(lb["max"], 1)
        if lb.get("source") == "explicit_task_constraint" and not (has_len_conflict and len_conflict_disclosed):
            add_err(
                "completeness",
                "LENGTH_EXCEEDS_MAX",
                f"Manuscript length ({measured_len} {length_unit}) exceeds explicit max budget ({lb['max']} {length_unit}).",
            )
        elif over_ratio > 0.15 and not len_conflict_disclosed:
            add_warn(
                "completeness",
                "LENGTH_OVER_DEFAULT",
                f"Manuscript length ({measured_len} {length_unit}) exceeds genre default max ({lb['max']} {length_unit}).",
            )

    if lb.get("min") and measured_len < lb["min"]:
        if lb.get("source") == "explicit_task_constraint" and not (has_len_conflict and len_conflict_disclosed):
            add_err(
                "completeness",
                "LENGTH_BELOW_MIN",
                f"Manuscript length ({measured_len} {length_unit}) is below explicit min budget ({lb['min']} {length_unit}).",
            )
        elif measured_len < int(lb["min"] * 0.6) and not len_conflict_disclosed:
            add_warn(
                "completeness",
                "LENGTH_SHORT",
                f"Manuscript length ({measured_len} {length_unit}) is substantially below genre default min ({lb['min']} {length_unit}).",
            )
    gates["gate1_completeness_and_length"] = "PASS" if len(errors) == g1_err_before else "FAIL"

    # =========================================================================
    # GATE 2: Numeric, Unit, Sample-Size, Figure/Table & Citation Fidelity
    # =========================================================================
    g2_err_before = len(errors)
    # Build source quantitative pools
    src_val_unit_pairs: List[Tuple[float, str, str]] = []
    src_all_numbers: Set[float] = set()
    src_sample_sizes: Set[int] = set()

    for f in ledger.get("facts", []):
        v = parse_float_safe(f.get("value"))
        if v is not None:
            src_all_numbers.add(v)
            u_norm = normalize_unit(f.get("unit") or "")
            src_val_unit_pairs.append((v, u_norm, f["raw_span"]))
            if f["fact_type"] == "sample_size":
                src_sample_sizes.add(int(round(v)))
        # Also collect endpoints of ranges/tolerances in source facts
        if f.get("range_or_pm"):
            for rm in re.findall(r"-?\d+(?:\.\d+)?", f["range_or_pm"]):
                rv = parse_float_safe(rm)
                if rv is not None:
                    src_all_numbers.add(rv)
                    src_val_unit_pairs.append((rv, normalize_unit(f.get("unit") or ""), f["raw_span"]))

    # Also collect all raw numbers in source text for safe secondary matching (e.g. years, counts)
    src_full_text = "\n".join(b["text"] for b in ledger.get("blocks", []))
    for m_num in re.finditer(r"(?<![A-Za-z0-9_])-?\d+(?:,\d{3})*(?:\.\d+)?(?![A-Za-z0-9_])", src_full_text):
        nv = parse_float_safe(m_num.group(0))
        if nv is not None:
            src_all_numbers.add(nv)

    # Collect explicitly justified conversions/roundings from change_log.json
    converted_values: Set[float] = set()
    logged_changed_text = ""
    for chg in changelog_obj.get("changes", []):
        act = str(chg.get("action", "")).lower()
        logged_changed_text += " " + str(chg.get("what_changed", "")) + " " + str(chg.get("rationale", ""))
        if any(k in act for k in ("round", "convert", "unit_conversion", "approx")):
            for nm in re.findall(r"-?\d+(?:\.\d+)?", str(chg.get("what_changed", ""))):
                fv = parse_float_safe(nm)
                if fv is not None:
                    converted_values.add(fv)

    # Strip explicit bounded analogy parentheticals tagged [ANALOGY] when checking fabricated scientific metrics
    manuscript_for_num = re.sub(r"\[ANALOGY:[^\]]+\]", "", manuscript)

    # 2a. Check every metric+unit in target manuscript against source ledger
    target_metrics_found: List[Tuple[float, str, str]] = []
    for m in METRIC_NUMBER_RE.finditer(manuscript_for_num):
        raw = m.group(0).strip()
        val = parse_float_safe(m.group("val"))
        unit_raw = m.group("unit").strip()
        unit_norm = normalize_unit(unit_raw)
        if val is None:
            continue
        # Ignore bare years like 2024年
        if unit_norm == "year" and 1900 <= val <= 2100:
            continue
        # Ignore small ordinal counts in prose like "1次", "2组", "3年" ONLY if not a precision unit;
        # keep strict for scientific/percent/sample units!
        is_prose_ordinal = unit_norm in ("count", "year", "month", "week", "day", "fold") and val in (1.0, 2.0, 3.0, 4.0, 5.0)
        target_metrics_found.append((val, unit_norm, raw))

        exact_pair_match = any(
            abs(sv - val) <= 1e-6 and su == unit_norm for sv, su, _ in src_val_unit_pairs
        )
        if exact_pair_match:
            continue

        # Check if same numeric value exists in source with a DIFFERENT unit -> UNIT DRIFT!
        same_val_diff_unit = [
            (sv, su, sraw) for sv, su, sraw in src_val_unit_pairs
            if abs(sv - val) <= 1e-6 and su != unit_norm and su not in ("", "stat")
        ]
        if same_val_diff_unit and val not in converted_values:
            # Allow count<->sample_size equivalence already normalized to "count"
            add_err(
                "fidelity",
                "UNIT_DRIFT",
                f"Metric '{raw}' matches source value {val} but changed unit from '{same_val_diff_unit[0][2]}' to '{unit_raw}' without logged unit conversion.",
                raw,
            )
            continue

        # Check if explicitly justified rounded/converted value in change_log
        if val in converted_values:
            continue

        # Check if value appears verbatim in source text with matching unit substring
        if val in src_all_numbers and is_prose_ordinal:
            continue

        # Otherwise: either numeric drift or fabricated metric!
        if not is_prose_ordinal:
            # Check if there's a close source value with the SAME unit (suggests numeric drift)
            same_unit_vals = [sv for sv, su, _ in src_val_unit_pairs if su == unit_norm]
            if same_unit_vals:
                closest = min(same_unit_vals, key=lambda x: abs(x - val))
                add_err(
                    "fidelity",
                    "NUMERIC_DRIFT_OR_FABRICATED",
                    f"Target metric '{raw}' does not match any source value with unit '{unit_raw}' (closest source value: {closest}).",
                    raw,
                )
            else:
                add_err(
                    "fidelity",
                    "FABRICATED_METRIC",
                    f"Target metric '{raw}' (unit '{unit_raw}') has no traceable match in source_ledger.json.",
                    raw,
                )

    # 2b. Check sample sizes in target manuscript
    for m in SAMPLE_SIZE_RE.finditer(manuscript_for_num):
        n_str = (m.group("n1") or m.group("n2") or m.group("n3") or "").replace(",", "")
        try:
            nv = int(n_str)
        except ValueError:
            continue
        if nv not in src_sample_sizes and float(nv) not in src_all_numbers and float(nv) not in converted_values:
            add_err(
                "fidelity",
                "SAMPLE_SIZE_DRIFT_OR_FABRICATED",
                f"Target sample size '{m.group(0)}' (n={nv}) is not grounded in source_ledger.json (source n values: {sorted(src_sample_sizes)}).",
                m.group(0),
            )

    # 2c. Check Figure / Table references (no invented Fig/Table IDs)
    src_fig_tabs: Set[Tuple[str, str]] = set()
    for r in ledger.get("figure_table_refs", []):
        norm = normalize_fig_table_ref(r["ref"])
        if norm:
            src_fig_tabs.add(norm)
            # Also allow parent figure number if source has Fig. 2a -> Fig. 2
            base_num = re.sub(r"[a-z]+$", "", norm[1])
            if base_num:
                src_fig_tabs.add((norm[0], base_num))

    target_fig_tabs: Set[Tuple[str, str]] = set()
    for m in FIG_TABLE_RE.finditer(manuscript):
        norm = normalize_fig_table_ref(m.group(0))
        if not norm:
            continue
        target_fig_tabs.add(norm)
        base_num = re.sub(r"[a-z]+$", "", norm[1])
        if norm not in src_fig_tabs and (norm[0], base_num) not in src_fig_tabs:
            add_err(
                "fidelity",
                "FABRICATED_FIG_TABLE_REF",
                f"Target references '{m.group(0)}' which does not exist in source_ledger.json.",
                m.group(0),
            )

    # 2d. Check inline citations against source citations (forbid invented numeric/author citations)
    src_citations = {c["citation"].strip() for c in ledger.get("citations", [])}
    # Expand numeric ranges like [1-3] -> 1, 2, 3
    src_cit_nums: Set[int] = set()
    for c in src_citations:
        if c.startswith("[") and c.endswith("]"):
            inner = c[1:-1]
            for part in re.split(r"[,，]", inner):
                part = part.strip()
                if re.fullmatch(r"\d+\s*[-–—]\s*\d+", part):
                    a, b = [int(x) for x in re.split(r"[-–—]", part)]
                    src_cit_nums.update(range(a, min(b + 1, a + 200)))
                elif part.isdigit():
                    src_cit_nums.add(int(part))

    for m in CITATION_RE.finditer(manuscript):
        cit = m.group(0).strip()
        if cit in src_citations:
            continue
        if cit.startswith("[") and cit.endswith("]"):
            nums = [int(x) for x in re.findall(r"\d+", cit)]
            if nums and all(n in src_cit_nums for n in nums):
                continue
        if cit not in src_full_text:
            add_err(
                "fidelity",
                "FABRICATED_CITATION",
                f"Inline citation '{cit}' was not found in source documents.",
                cit,
            )

    # 2e. Check P0 Must-Keep retention (headline sample sizes and P0 metrics must be kept OR logged in change_log)
    p0_missing_unlogged = []
    for item in plan.get("p0_must_keep_checklist", []):
        if item["fact_type"] not in ("sample_size", "metric_with_unit"):
            continue
        val = parse_float_safe(item.get("value"))
        if val is None:
            continue
        raw_span = item["raw_span"]
        val_present = any(abs(tv - val) <= 1e-6 for tv, _, _ in target_metrics_found) or (
            str(int(val)) in manuscript if val == int(val) else str(val) in manuscript
        )
        logged = (raw_span in logged_changed_text) or (str(item["value"]) in logged_changed_text) or (
            item["locator"] in json.dumps(changelog_obj.get("changes", []), ensure_ascii=False)
        )
        if not val_present and not logged:
            p0_missing_unlogged.append(f"{item['fact_id']}({raw_span} @ {item['locator']})")

    if p0_missing_unlogged:
        # Error if more than half of P0 quantitative facts were silently dropped, else warning
        total_p0_quant = sum(
            1 for item in plan.get("p0_must_keep_checklist", [])
            if item["fact_type"] in ("sample_size", "metric_with_unit")
        )
        if total_p0_quant > 0 and len(p0_missing_unlogged) / total_p0_quant >= 0.5:
            add_err(
                "fidelity",
                "SILENT_P0_EVIDENCE_DROP",
                f"Dropped >=50% of P0 quantitative facts without change_log rationale: {', '.join(p0_missing_unlogged[:6])}",
            )
        else:
            add_warn(
                "fidelity",
                "UNLOGGED_P0_OMISSION",
                f"Some P0 facts were omitted without an explicit change_log entry: {', '.join(p0_missing_unlogged[:6])}",
            )

    gates["gate2_numeric_and_evidence_fidelity"] = "PASS" if len(errors) == g2_err_before else "FAIL"

    # =========================================================================
    # GATE 3: Mandatory Qualifier & Applicability Boundary Preservation
    # =========================================================================
    g3_err_before = len(errors)
    src_qual_cats = ledger.get("mandatory_qualifier_categories", {})
    low_ms = manuscript.lower()
    for qcat_def in ladder.get("mandatory_qualifier_categories", []):
        cat = qcat_def["category"]
        if cat not in src_qual_cats:
            continue
        req_en = qcat_def.get("required_target_any_en", [])
        req_zh = qcat_def.get("required_target_any_zh", [])
        kept = any(tok.lower() in low_ms for tok in req_en) or any(tok in manuscript for tok in req_zh)
        if not kept:
            add_err(
                "qualifiers",
                "DROPPED_MANDATORY_QUALIFIER",
                f"Source carries mandatory '{cat}' qualifier ({src_qual_cats[cat]}), but target manuscript omitted this scope boundary.",
            )
    gates["gate3_qualifier_preservation"] = "PASS" if len(errors) == g3_err_before else "FAIL"

    # =========================================================================
    # GATE 4: Epistemic Claim-Strength Calibration (说得准)
    # =========================================================================
    g4_err_before = len(errors)
    guardrails = plan.get("epistemic_guardrails", {})
    forb_esc = ladder.get("forbidden_escalations", {})

    # 4a. Correlation -> Causation check
    if guardrails.get("forbid_causal_verbs"):
        c2c = forb_esc.get("correlation_to_causation", {})
        for pat in c2c.get("target_forbidden_en", []):
            for m in re.finditer(pat, manuscript, re.I):
                if not is_negated(manuscript, m.start()):
                    ctx = manuscript[max(0, m.start() - 35) : min(len(manuscript), m.end() + 45)]
                    add_err(
                        "calibration",
                        "CORRELATION_TO_CAUSATION_ESCALATION",
                        f"Source is observational/correlational only, but target asserts causal phrase '{m.group(0)}'.",
                        ctx,
                    )
        for zh_tok in c2c.get("target_forbidden_zh", []):
            for m in re.finditer(re.escape(zh_tok), manuscript):
                if not is_negated(manuscript, m.start()):
                    ctx = manuscript[max(0, m.start() - 25) : min(len(manuscript), m.end() + 35)]
                    add_err(
                        "calibration",
                        "CORRELATION_TO_CAUSATION_ESCALATION",
                        f"源文仅支持相关性/观察性结论，但改写稿使用了因果断言“{zh_tok}”。",
                        ctx,
                    )

    # 4b. Preliminary/Preclinical -> Definitive/Clinical/Industrial check
    if guardrails.get("forbid_definitive_hype"):
        for rule_key in ("preliminary_to_definitive", "preclinical_to_clinical_or_industrial"):
            rule = forb_esc.get(rule_key, {})
            for pat in rule.get("target_forbidden_en", []):
                for m in re.finditer(pat, manuscript, re.I):
                    if not is_negated(manuscript, m.start()):
                        ctx = manuscript[max(0, m.start() - 35) : min(len(manuscript), m.end() + 45)]
                        add_err(
                            "calibration",
                            "EPISTEMIC_OVERCLAIM",
                            f"Exceeds source ceiling ({guardrails.get('recommended_max_level')}): forbidden phrase '{m.group(0)}'.",
                            ctx,
                        )
            for zh_tok in rule.get("target_forbidden_zh", []):
                for m in re.finditer(re.escape(zh_tok), manuscript):
                    if not is_negated(manuscript, m.start()):
                        ctx = manuscript[max(0, m.start() - 25) : min(len(manuscript), m.end() + 35)]
                        add_err(
                            "calibration",
                            "EPISTEMIC_OVERCLAIM",
                            f"超出源文证据等级上限（{guardrails.get('recommended_max_level')}）：出现过度断言“{zh_tok}”。",
                            ctx,
                        )
    gates["gate4_epistemic_calibration"] = "PASS" if len(errors) == g4_err_before else "FAIL"

    # =========================================================================
    # GATE 5: Readability, First-Use Abbreviation Expansion & Locked Glossary
    # =========================================================================
    g5_err_before = len(errors)
    # 5a. Check first-use expansion for every non-universal technical acronym in manuscript
    # Exclude bracketed honesty tags like [CONFIDENTIAL_HOLD] or [MISSING_CITATION]
    ms_no_tags = re.sub(r"\[[A-Z0-9_:-]{3,}\]", "", manuscript)
    checked_acronyms: Set[str] = set()
    for m in STANDALONE_ACRONYM_RE.finditer(ms_no_tags):
        acr = m.group(1)
        if acr in checked_acronyms or acr in COMMON_UPPER_STOPWORDS or acr in universal_allowlist:
            continue
        # Skip figure/paragraph/term/change IDs like T-P01, CHG-001, F001, S01
        if re.fullmatch(r"(?:T-P\d+|CHG-\d+|TERM-\d+|ANOM-\d+|S\d+-B\d+|F\d+|S\d+)", acr):
            continue
        checked_acronyms.add(acr)
        if not is_acronym_expanded_at_first_use(ms_no_tags, acr):
            add_err(
                "terminology",
                "UNEXPANDED_ACRONYM_FIRST_USE",
                f"Technical acronym '{acr}' appears in the manuscript without an explicit first-use expansion (e.g., Full Name ({acr}) or 中文全称（{acr}）).",
                acr,
            )

    # 5b. Check locked glossary compliance (forbidden synonyms + placeholder check + mixed-case acronyms)
    for entry in glossary.get("entries", []):
        exp = str(entry.get("first_use_expansion", ""))
        acr = str(entry.get("acronym", "")).strip()
        if "[NEEDS_EXPANSION:" in exp:
            # Error only if that acronym actually appears in the manuscript without resolution
            if acr and re.search(rf"(?<![A-Za-z0-9]){re.escape(acr)}(?![A-Za-z0-9])", ms_no_tags):
                add_err(
                    "terminology",
                    "UNRESOLVED_GLOSSARY_ENTRY",
                    f"Locked glossary entry {entry.get('term_id')} still has placeholder '{exp}' while '{acr}' is used in manuscript.",
                )
        elif acr and acr not in checked_acronyms and acr not in COMMON_UPPER_STOPWORDS and acr not in universal_allowlist:
            if re.search(rf"(?<![A-Za-z0-9]){re.escape(acr)}(?![A-Za-z0-9])", ms_no_tags):
                checked_acronyms.add(acr)
                if not is_acronym_expanded_at_first_use(ms_no_tags, acr):
                    add_err(
                        "terminology",
                        "UNEXPANDED_ACRONYM_FIRST_USE",
                        f"Glossary acronym '{acr}' appears in the manuscript without an explicit first-use expansion.",
                        acr,
                    )

        # Mask out the canonical locked term, first-use expansion, and their base phrase (without parenthetical acronym)
        # so substring synonyms never false-positive inside the canonical locked expression.
        ms_for_syn = manuscript
        allowed_set = set()
        for raw_p in (
            str(entry.get("first_use_expansion", "")).strip(),
            str(entry.get("locked_target_term", "")).strip(),
        ):
            if raw_p:
                allowed_set.add(raw_p)
                base_p = re.sub(r"\s*[（(][^)）]+[）)]\s*", "", raw_p).strip()
                if len(base_p) >= 2:
                    allowed_set.add(base_p)
        for allowed_phrase in sorted(allowed_set, key=len, reverse=True):
            ms_for_syn = ms_for_syn.replace(allowed_phrase, " ")

        for forb in entry.get("forbidden_synonyms") or []:
            forb_s = str(forb).strip()
            if not forb_s:
                continue
            # Use ASCII boundary for pure ASCII synonyms, exact substring for Chinese
            if re.fullmatch(r"[A-Za-z0-9\-\s]+", forb_s):
                pat = rf"(?<![A-Za-z0-9]){re.escape(forb_s)}(?![A-Za-z0-9])"
                hit = re.search(pat, ms_for_syn, re.I)
            else:
                hit = re.search(re.escape(forb_s), ms_for_syn)
            if hit:
                add_err(
                    "terminology",
                    "FORBIDDEN_SYNONYM_DRIFT",
                    f"Terminology drift for {entry.get('term_id')}: found forbidden synonym '{forb_s}' instead of locked term '{entry.get('locked_target_term')}'.",
                    hit.group(0),
                )

    # 5c. Check unexplained raw LaTeX in public/non-expert genres
    if not plan.get("allow_raw_latex_formulas", False):
        m_tex = RAW_LATEX_RE.search(manuscript)
        if m_tex:
            add_err(
                "terminology",
                "UNEXPLAINED_RAW_FORMULA",
                f"Genre '{plan.get('target_genre')}' forbids raw LaTeX/untranslated formula '{m_tex.group(0)[:60]}'; translate conceptually for target readers.",
                m_tex.group(0),
            )
    gates["gate5_readability_and_terminology"] = "PASS" if len(errors) == g5_err_before else "FAIL"

    # =========================================================================
    # GATE 6: Paragraph-Level Traceability & Change Log with Rationale (接得住)
    # =========================================================================
    g6_err_before = len(errors)
    valid_locators = {b["locator"] for b in ledger.get("blocks", [])}
    valid_files = {s["file"] for s in ledger.get("sources", [])}
    trace_paras = trace_obj.get("paragraphs", [])

    if not trace_paras:
        add_err("traceability", "EMPTY_TRACEABILITY_MAP", "paragraph_traceability.json has zero paragraph entries.")
    else:
        if len(trace_paras) < max(1, len(body_paras) - 2):
            add_err(
                "traceability",
                "TRACEABILITY_COVERAGE_GAP",
                f"Manuscript has {len(body_paras)} body paragraphs, but paragraph_traceability.json only maps {len(trace_paras)} entries.",
            )
        for p in trace_paras:
            pid = p.get("paragraph_id", "?")
            locs = p.get("source_locators") or []
            if not locs:
                add_err("traceability", "MISSING_PARAGRAPH_LOCATOR", f"Paragraph {pid} has empty source_locators.")
                continue
            for loc in locs:
                if loc.startswith("[") and loc.endswith("]"):
                    continue
                # Accept exact block locator OR file-prefix locator matching an ingested source
                if loc not in valid_locators and not any(loc.startswith(f + "#") or loc == f for f in valid_files):
                    add_warn(
                        "traceability",
                        "UNMATCHED_LOCATOR_FORMAT",
                        f"Paragraph {pid} locator '{loc}' does not exactly match an indexed block locator in source_ledger.json.",
                    )

    changes = changelog_obj.get("changes", [])
    for idx, chg in enumerate(changes, start=1):
        cid = chg.get("change_id", f"idx-{idx}")
        if not str(chg.get("rationale", "")).strip():
            add_err("traceability", "MISSING_CHANGE_RATIONALE", f"Change record {cid} is missing a rationale.")
        if not str(chg.get("what_changed", "")).strip():
            add_err("traceability", "MISSING_CHANGE_DETAIL", f"Change record {cid} is missing what_changed.")
        if strict and str(chg.get("target_paragraph", "")).strip().upper() == "TBD":
            add_err("traceability", "UNRESOLVED_CHANGE_TARGET", f"Change record {cid} still has target_paragraph='TBD'.")
        if not isinstance(chg.get("needs_author_confirm"), bool):
            add_warn("traceability", "NON_BOOL_CONFIRM_FLAG", f"Change record {cid} should set boolean needs_author_confirm.")
    gates["gate6_traceability_and_changelog"] = "PASS" if len(errors) == g6_err_before else "FAIL"

    # =========================================================================
    # GATE 7: Anomaly, Confidentiality & Honest Uncertainty Disclosure
    # =========================================================================
    g7_err_before = len(errors)
    hc_blob = json.dumps(result_obj.get("human_confirm_items", []), ensure_ascii=False)
    disclosure_blob = uncertainty_blob + "\n" + hc_blob + "\n" + json.dumps(changes, ensure_ascii=False)

    for anom in ledger.get("anomalies", []):
        code = anom["code"]
        disclosed = (
            code in disclosure_blob
            or anom["anomaly_id"] in disclosure_blob
            or (code == "CONFIDENTIAL_OR_UNPUBLISHED" and any(k in disclosure_blob for k in ("CONFIDENTIAL", "UNPUBLISHED", "保密", "未发表", "脱敏")))
            or (code == "SOURCE_CONTRADICTION" and any(k in disclosure_blob for k in ("CONTRADICTION", "矛盾", "不一致", "冲突")))
            or (code == "MISSING_CITATION" and any(k in disclosure_blob for k in ("MISSING_CITATION", "缺引用", "citation")))
            or (code == "LENGTH_GENRE_CONFLICT" and any(k in disclosure_blob for k in ("LENGTH_GENRE_CONFLICT", "篇幅", "字数")))
            or (code == "UNREADABLE_OR_GARBLED" and any(k in disclosure_blob for k in ("UNREADABLE", "乱码", "无法读取")))
        )
        if not disclosed:
            add_err(
                "anomalies",
                f"UNDISCLOSED_{code}",
                f"Source anomaly {anom['anomaly_id']} ({code} @ {anom['locator']}) was NOT disclosed in result.json uncertainty/human_confirm_items or change_log.",
            )

        # Extra check for confidential/unpublished data in external genres
        if code == "CONFIDENTIAL_OR_UNPUBLISHED" and plan.get("target_genre") in (
            "popular_science", "media_press_release", "tech_transfer_pitch", "policy_or_clinical_brief"
        ):
            has_gate_marker = any(
                tok in manuscript or tok in disclosure_blob
                for tok in ("[CONFIDENTIAL_HOLD]", "[UNPUBLISHED_DATA]", "保密", "未发表", "专利申请中", "redacted", "confidential")
            )
            if not has_gate_marker:
                add_err(
                    "anomalies",
                    "CONFIDENTIAL_GATE_MISSING",
                    f"Source contains confidential/unpublished data ({anom['locator']}), yet neither manuscript nor handoff logs show a redaction/hold gate.",
                )
    gates["gate7_anomaly_disclosure"] = "PASS" if len(errors) == g7_err_before else "FAIL"

    # =========================================================================
    # GATE 8: Harbor result.json Contract Compliance
    # =========================================================================
    g8_err_before = len(errors)
    if result_obj:
        expected_cid = brief.get("case_id")
        if result_obj.get("case_id") != expected_cid:
            add_err(
                "contract",
                "CASE_ID_MISMATCH",
                f"result.json case_id='{result_obj.get('case_id')}' does not match expected '{expected_cid}'.",
            )

        status_val = str(result_obj.get("status", "")).strip()
        if status_val not in ("completed", "completed_with_warnings", "partial", "failed"):
            add_err("contract", "INVALID_STATUS", f"Invalid status '{status_val}' in result.json.")
        elif strict and status_val == "partial":
            add_err("contract", "PARTIAL_STATUS_IN_STRICT", "result.json still has status='partial' in strict final verification.")

        for req_field in brief.get("required_output_fields", []):
            if req_field not in result_obj:
                add_err("contract", "MISSING_OUTPUT_CONTRACT_FIELD", f"Missing required output_contract key '{req_field}' in result.json.")
            else:
                val = result_obj[req_field]
                if val is None or (isinstance(val, str) and (not val.strip() or "[PENDING_STAGE3_DRAFT" in val)):
                    add_err("contract", "EMPTY_OR_PLACEHOLDER_CONTRACT_FIELD", f"Required output_contract key '{req_field}' is empty or still holds a checkpoint placeholder.")

        if not result_obj.get("sources"):
            add_err("contract", "MISSING_SOURCES_LIST", "result.json must include non-empty 'sources' metadata.")
        if "uncertainty" not in result_obj:
            add_err("contract", "MISSING_UNCERTAINTY_FIELD", "result.json must include an explicit 'uncertainty' list.")
        if "change_records" not in result_obj:
            add_err("contract", "MISSING_CHANGE_RECORDS", "result.json must include 'change_records'.")

        artifacts = result_obj.get("artifacts")
        if isinstance(artifacts, dict):
            for k, path_str in artifacts.items():
                if isinstance(path_str, str) and path_str.strip():
                    p = Path(path_str)
                    if not p.is_file():
                        add_err("contract", "MISSING_DECLARED_ARTIFACT", f"Declared artifact '{k}' does not exist on disk: {path_str}")
    gates["gate8_harbor_contract"] = "PASS" if len(errors) == g8_err_before else "FAIL"

    # Optional Markdown companion exports
    exported_files: List[str] = []
    if export_reports:
        if trace_path.is_file():
            md_p = trace_path.with_suffix(".md")
            md_p.write_text(render_traceability_md(trace_obj), encoding="utf-8")
            exported_files.append(str(md_p))
        if changelog_path.is_file():
            md_p = changelog_path.with_suffix(".md")
            md_p.write_text(render_changelog_md(changelog_obj), encoding="utf-8")
            exported_files.append(str(md_p))

    passed = len(errors) == 0
    report: Dict[str, Any] = {
        "schema_version": "1.0.0",
        "case_id": brief.get("case_id"),
        "verdict": "PASS" if passed else "FAIL",
        "strict_mode": strict,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "measured_length": {"value": measured_len, "unit": length_unit, "budget": lb},
        "body_paragraph_count": len(body_paras),
        "gates": gates,
        "errors": errors,
        "warnings": warnings,
        "exported_markdown_reports": exported_files,
    }

    if output_report is not None:
        output_report.parent.mkdir(parents=True, exist_ok=True)
        output_report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Stage 4: Independent 4-pillar verification of translational writing deliverables and Harbor contract."
    )
    parser.add_argument("--manuscript", default="/app/output/translational_draft.md", help="Path to target editable manuscript.")
    parser.add_argument("--brief", default="/app/work/case_brief.json", help="Path to case_brief.json.")
    parser.add_argument("--ledger", default="/app/work/source_ledger.json", help="Path to source_ledger.json.")
    parser.add_argument("--plan", default="/app/work/transfer_plan.json", help="Path to transfer_plan.json.")
    parser.add_argument("--glossary", default="/app/output/locked_glossary.json", help="Path to locked_glossary.json.")
    parser.add_argument("--trace", default="/app/output/paragraph_traceability.json", help="Path to paragraph_traceability.json.")
    parser.add_argument("--changelog", default="/app/output/change_log.json", help="Path to change_log.json.")
    parser.add_argument("--result", default="/app/output/result.json", help="Path to Harbor result.json.")
    parser.add_argument("--resources-dir", default=str(DEFAULT_RESOURCES_DIR), help="Resources directory.")
    parser.add_argument("--output-report", default="/app/work/verify_report.json", help="Output path for verify_report.json.")
    parser.add_argument("--strict", action="store_true", help="Exit with code 1 if any error is found (and forbid status='partial').")
    parser.add_argument("--export-reports", action="store_true", help="Export companion paragraph_traceability.md and change_log.md.")
    args = parser.parse_args()

    report = run_verify(
        manuscript_path=Path(args.manuscript),
        brief_path=Path(args.brief),
        ledger_path=Path(args.ledger),
        plan_path=Path(args.plan),
        glossary_path=Path(args.glossary),
        trace_path=Path(args.trace),
        changelog_path=Path(args.changelog),
        result_path=Path(args.result),
        resources_dir=Path(args.resources_dir),
        output_report=Path(args.output_report) if args.output_report else None,
        strict=args.strict,
        export_reports=args.export_reports,
    )

    ml = report["measured_length"]
    print(
        f"[VERIFY {report['verdict']}] case_id={report['case_id']} "
        f"errors={report['error_count']} warnings={report['warning_count']} "
        f"length={ml['value']} {ml['unit']} paras={report['body_paragraph_count']}"
    )
    for gname, gstat in report["gates"].items():
        print(f"  {gname}: {gstat}")
    for err in report["errors"]:
        print(f"  ERROR [{err['gate']}:{err['code']}] {err['message']}")
    for warn in report["warnings"]:
        print(f"  WARN  [{warn['gate']}:{warn['code']}] {warn['message']}")

    if args.strict and report["error_count"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
