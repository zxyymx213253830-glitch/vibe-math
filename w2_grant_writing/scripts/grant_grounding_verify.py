#!/usr/bin/env python3
"""Script 3: Strict Grounding, Attribution, Anti-Hallucination & Output-Contract Verifier.

Audits the final drafted grant proposal (.md/.tex) and /app/output/result.json against
/app/work/grant_index.json, /app/work/grant_alignment.json, and /input/case.json:
  1. Verbatim case_id and full output_contract field completeness in result.json
  2. Citation & source-ID grounding (catches fabricated references, DOIs, arXiv IDs, prestige venues)
  3. External-Author vs Applicant attribution guard (catches misattributed external papers / fake PI bios)
  4. Quantitative / preliminary metric grounding (separating completed facts vs proposed targets)
  5. Budget cap & alignment cross-check + fabricated IRB/IACUC/ethics approval code detection
  6. Mandatory [MISSING_IN_SOURCE:<field>] / [TO_BE_CONFIRMED_BY_PI] disclosure check
  7. Three-level traceability verification (Paragraph -> Element -> Indexed Source Locator)

Baseline: Python 3.8+ standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


SRC_ID_RE = re.compile(r"\b(SRC-\d{4})\b")
DOC_ID_RE = re.compile(r"\b(DOC-\d{2})\b")
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s,;)\]>\"']+)\b", re.IGNORECASE)
ARXIV_RE = re.compile(r"\b(arXiv:\s*\d{4}\.\d{4,5}(?:v\d+)?)\b", re.IGNORECASE)
CITE_TEX_RE = re.compile(r"\\cite[a-zA-Z*]*\{([^}]+)\}")
AUTHOR_YEAR_RE = re.compile(
    r"(?:\b([A-Z][A-Za-z'\-]{2,})(?:\s+(?:et\s+al\.|&\s+[A-Z][A-Za-z'\-]+|and\s+[A-Z][A-Za-z'\-]+))?"
    r"\s*\(\s*((?:19|20)\d{2}[a-z]?)\s*\))"
    r"|(?:\(\s*([A-Z][A-Za-z'\-]{2,})(?:\s+(?:et\s+al\.|&\s+[A-Z][A-Za-z'\-]+|and\s+[A-Z][A-Za-z'\-]+))?"
    r"\s*,\s*((?:19|20)\d{2}[a-z]?)\s*\))"
)

NON_AUTHOR_WORDS = {
    "Aim", "Aims", "Table", "Figure", "Fig", "Section", "Sec", "Phase", "Year", "Month",
    "Stage", "Task", "Work", "Package", "Budget", "Direct", "Indirect", "Total", "Grant",
    "National", "Foundation", "Horizon", "Europe", "March", "April", "June", "July",
    "August", "September", "October", "November", "December", "January", "February",
    "Model", "Method", "Dataset", "Baseline", "Protocol", "Version", "Revision", "Case",
    "Draft", "Review", "Milestone", "Deliverable", "Risk", "Plan", "Summary", "Report",
}

PRESTIGE_VENUES_EXACT = [
    "Nature", "Science", "Cell", "NEJM", "New England Journal of Medicine",
    "The Lancet", "Lancet", "JAMA", "PNAS", "Nature Medicine", "Nature Methods",
    "Nature Biotechnology", "Nature Communications", "Nature Machine Intelligence",
    "Science Translational Medicine", "Science Advances", "IEEE TPAMI",
]
PUB_CONTEXT_RE = re.compile(
    r"(?:published|paper|article|journal|manuscript|preprint|et\s+al\.|\b(?:19|20)\d{2}\b|"
    r"发表|论文|期刊|子刊|主刊|文章|代表作)",
    re.IGNORECASE,
)
AUTHOR_YEAR_ZH_RE = re.compile(
    r"(?:([\u4e00-\u9fff]{2,4}等)\s*[（(]\s*((?:19|20)\d{2})\s*[）)])"
    r"|(?:[（(]\s*([\u4e00-\u9fff]{2,4}等)\s*[,，]\s*((?:19|20)\d{2})\s*[）)])"
)
NON_AUTHOR_ZH = {"计划等", "指南等", "政策等", "项目等", "材料等", "数据等", "方法等", "模型等", "指标等"}

APPLICANT_CLAIM_ZH_RE = re.compile(
    r"(?:本课题组|申请人|本团队|项目负责人|我方|我们)"
    r"(?:[^，。；！？\n]{0,18}?"
    r"(?:前期|此前|近[三五35]年|已经?|曾|在前期|在预实验|于\s*(?:19|20)\d{2})[^，。；！？\n]{0,18}?"
    r"(?<![拟将])(?:发表|证明|发现|完成|构建|获得|主持|承担|测得|实现|开发|建立|验证|达到)"
    r"|\s*(?:的)?\s*H-?(?:index|指数)"
    r"|[^，。；！？\n]{0,12}?(?:已发表|已证明|已完成|已构建|已获得|曾主持|已实现|已建立|已验证|前期实验|预实验(?:结果|表明|显示|达到)))",
    re.IGNORECASE,
)
APPLICANT_CLAIM_EN_RE = re.compile(
    r"\b(?:our\s+(?:team|group|lab|laboratory)\s+(?:previously|already|has|have)?\s*"
    r"(?:published|demonstrated|achieved|obtained|shown|developed|validated|completed|reported|built)|"
    r"our\s+preliminary\s+(?:data|results|experiments|study|work)\s+(?:show|showed|demonstrate|demonstrated|achieved|reached|indicate)|"
    r"we\s+(?:previously|already|have)\s+(?:published|demonstrated|achieved|obtained|shown|developed|validated|completed)|"
    r"(?:the\s+)?PI(?:'s)?\s+(?:H-?index|prior\s+grants?|publications?|preliminary\s+data|track\s+record)\s*(?:is|=|includes|of\s+\d+))\b",
    re.IGNORECASE,
)
DISCLOSURE_QUALIFIER_RE = re.compile(
    r"(?:\[MISSING_IN_SOURCE|\[TO_BE_CONFIRMED_BY_PI\]|\[UNVERIFIED|缺失|未提供|尚未提供|"
    r"待申请人|待补充|由申请人补充|归外部作者|外部作者|非申请人|并非申请人|"
    r"not\s+provided|not\s+supplied|absent\s+(?:from|in)\s+(?:the\s+)?source|"
    r"missing\s+in\s+source|external\s+author|to\s+be\s+confirmed|no\s+applicant\s+evidence|"
    r"do\s+not\s+attribute|cannot\s+be\s+attributed)",
    re.IGNORECASE,
)

PROPOSED_LINE_RE = re.compile(
    r"(?:\[PROPOSED\]|\[TO_BE_CONFIRMED_BY_PI\]|\[MISSING_IN_SOURCE|"
    r"拟达到|拟实现|拟提升|拟构建|拟开展|拟完成|拟采用|预期|目标|考核指标|验收指标|计划在|"
    r"we\s+will|we\s+propose|aim\s+to|target\s*(?:is|of|:|>=|<=)?|expected\s+to|"
    r"planned\s+to|projected|will\s+achieve|success\s+criteri|deliverable|milestone|DEL-\d+|MS-\d+)",
    re.IGNORECASE,
)
COMPLETED_FACT_LINE_RE = re.compile(
    r"(?:\[COMPLETED\]|前期|预实验|实验表明|实验结果|实测|测得|已达到|已实现|已发表|已证明|"
    r"结果表明|数据显示|报道称|H-?指数|主持\s*\d+|preliminary|pilot|achieved|demonstrated|"
    r"reached|measured|observed|reported|showed|found\s+that|obtained|H-?index|"
    r"\b(?:AUC|AUROC|F1|accuracy|RMSE|MAE|R\^?2|p\s*[<≤=])\b)",
    re.IGNORECASE,
)
METRIC_EXTRACT_RE = re.compile(
    r"(?:\b(?P<label>AUC|AUROC|AUPRC|F1(?:-score)?|accuracy|RMSE|MAE|R\^?2|H-?index)\s*[:=≈~]?\s*(?P<val1>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<u1>%)?)"
    r"|(?:(?P<label_zh>准确率|灵敏度|特异度|精度|H-?指数)\s*(?:为|达|达到|[:=≈~])?\s*(?P<val_zh>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<u_zh>%)?)"
    r"|(?:\b(?P<label_n>[nN])\s*=\s*(?P<val_n>\d+(?:,\d{3})*))"
    r"|(?:\b(?P<val3>0\.\d+)\s+(?P<label3>AUC|AUROC|AUPRC|F1(?:-score)?|R\^?2)\b)"
    r"|(?:(?P<val2>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<u2>%|fold|×|x\b|ms\b|Hz\b|MPa\b|nm\b|mg/L))",
    re.IGNORECASE,
)
ETHICS_CODE_RE = re.compile(
    r"(?:\b(?:IRB|IACUC|IEC|ERC)\s*(?:No\.?|ID|#|Protocol|Approval)?\s*[:：\-#]?\s*([A-Z0-9][A-Z0-9\-/]{3,24}))"
    r"|(?:(?:伦理批件号|伦理审查编号|伦理编号|动物伦理号)\s*[:：为]?\s*([A-Za-z0-9][A-Za-z0-9\-/]{3,24}))",
    re.IGNORECASE,
)
TOTAL_BUDGET_LINE_RE = re.compile(
    r"(?:总经费|经费总计|预算总计|总预算|申请经费总额|grand\s+total|total\s+(?:requested\s+)?budget|total\s+project\s+cost)"
    r"[^0-9\n]{0,20}([$€¥]|USD|EUR|CNY|RMB)?\s*([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)\s*(万元|万|元|USD|EUR|CNY|RMB|k)?",
    re.IGNORECASE,
)


def write_json_lf(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def normalize_num(raw: str) -> Optional[str]:
    """Normalize numeric string to canonical decimal representation without trailing zeros."""
    s = raw.replace(",", "").strip()
    try:
        d = Decimal(s)
    except (InvalidOperation, ValueError):
        return None
    norm = format(d.normalize(), "f")
    if "." in norm:
        norm = norm.rstrip("0").rstrip(".")
    return norm or "0"


def extract_output_contract_keys(output_contract: Any) -> List[str]:
    """Extract required output_contract field names across supported schema formats."""
    req_keys: List[str] = []
    if isinstance(output_contract, list):
        for item in output_contract:
            if isinstance(item, str):
                req_keys.append(item)
            elif isinstance(item, dict) and "name" in item:
                req_keys.append(str(item["name"]))
    elif isinstance(output_contract, dict):
        if isinstance(output_contract.get("required_fields"), list):
            req_keys.extend(str(x) for x in output_contract["required_fields"])
        if isinstance(output_contract.get("required"), list):
            req_keys.extend(str(x) for x in output_contract["required"])
        if isinstance(output_contract.get("fields"), dict):
            req_keys.extend(str(k) for k in output_contract["fields"].keys())
        elif isinstance(output_contract.get("fields"), list):
            for x in output_contract["fields"]:
                if isinstance(x, str):
                    req_keys.append(x)
                elif isinstance(x, dict) and "name" in x:
                    req_keys.append(str(x["name"]))
        if isinstance(output_contract.get("properties"), dict) and not req_keys:
            req_keys.extend(str(k) for k in output_contract["properties"].keys())
        if isinstance(output_contract.get("schema"), dict):
            req_keys.extend(extract_output_contract_keys(output_contract["schema"]))
        if isinstance(output_contract.get("result_json"), dict):
            req_keys.extend(extract_output_contract_keys(output_contract["result_json"]))
        meta_keys = {
            "required_fields", "required", "fields", "properties", "schema", "type",
            "artifacts", "files", "output_files", "deliverables", "result_json", "description",
            "format", "version", "notes", "additionalProperties",
        }
        if not req_keys:
            for k in output_contract.keys():
                if k not in meta_keys and not k.startswith("$"):
                    req_keys.append(str(k))
    seen: Set[str] = set()
    out: List[str] = []
    for k in req_keys:
        if k and k not in seen:
            seen.add(k)
            out.append(k)
    return out


def build_grounding_corpus(
    grant_index: Dict[str, Any],
    alignment_data: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Assemble lookup sets of all verified source IDs, citations, numbers, venues, and raw text."""
    valid_src_ids: Set[str] = {s["source_id"] for s in grant_index.get("sources", []) if s.get("source_id")}
    valid_doc_ids: Set[str] = {d["doc_id"] for d in grant_index.get("documents", []) if d.get("doc_id")}

    full_text_parts: List[str] = []
    for s in grant_index.get("sources", []):
        full_text_parts.append(str(s.get("text", "")))
    for c in grant_index.get("entities", {}).get("citations", []):
        full_text_parts.append(json.dumps(c, ensure_ascii=False))
    for b in grant_index.get("entities", {}).get("budget_items", []):
        full_text_parts.append(json.dumps(b, ensure_ascii=False))
    for e in grant_index.get("entities", {}).get("ethics_and_biosafety", []):
        full_text_parts.append(str(e.get("statement", "")))

    corpus_text = "\n".join(full_text_parts)
    corpus_low = corpus_text.lower()

    # Valid citation keys, DOIs, arXiv IDs, author-year pairs
    valid_cite_keys: Set[str] = set()
    valid_dois: Set[str] = set()
    valid_arxivs: Set[str] = set()
    valid_author_years: Set[Tuple[str, str]] = set()

    for c in grant_index.get("entities", {}).get("citations", []):
        ck = str(c.get("cite_key", "")).strip()
        if ck:
            valid_cite_keys.add(ck.lower())
        doi = str(c.get("doi") or (ck if c.get("kind") == "doi" else "")).strip().lower()
        if doi:
            valid_dois.add(doi)
        if c.get("kind") == "arxiv":
            valid_arxivs.add(ck.lower().replace(" ", ""))
        auth = str(c.get("author", "")).strip()
        yr = str(c.get("year", "")).strip()
        if auth and yr:
            for token in re.findall(r"[A-Za-z'\-]{2,}", auth):
                valid_author_years.add((token.lower(), yr[:4]))

    for dm in DOI_RE.finditer(corpus_text):
        valid_dois.add(dm.group(1).rstrip(".,;)").lower())
    for am in ARXIV_RE.finditer(corpus_text):
        valid_arxivs.add(re.sub(r"\s+", "", am.group(1)).lower())

    # Valid grounded numbers from all indexed sources + alignment computed totals
    grounded_nums: Set[str] = set()
    for m in re.finditer(r"\d+(?:,\d{3})*(?:\.\d+)?", corpus_text):
        nn = normalize_num(m.group(0))
        if nn is not None:
            grounded_nums.add(nn)
    if alignment_data:
        bt = alignment_data.get("budget_and_timeline", {})
        for k in ("computed_direct_total", "computed_indirect_total", "computed_grand_total", "funding_cap", "computed_total_person_months"):
            if bt.get(k) is not None:
                nn = normalize_num(str(bt[k]))
                if nn is not None:
                    grounded_nums.add(nn)
        for cs in bt.get("category_summaries", []):
            if cs.get("computed_subtotal") is not None:
                nn = normalize_num(str(cs["computed_subtotal"]))
                if nn is not None:
                    grounded_nums.add(nn)

    # Verified applicant text corpus (if applicant docs exist)
    applicant_parts = [
        str(s.get("text", ""))
        for s in grant_index.get("sources", [])
        if s.get("attribution") == "applicant_verified"
    ]
    applicant_corpus_low = "\n".join(applicant_parts).lower()

    return {
        "valid_src_ids": valid_src_ids,
        "valid_doc_ids": valid_doc_ids,
        "valid_cite_keys": valid_cite_keys,
        "valid_dois": valid_dois,
        "valid_arxivs": valid_arxivs,
        "valid_author_years": valid_author_years,
        "grounded_nums": grounded_nums,
        "corpus_text": corpus_text,
        "corpus_low": corpus_low,
        "applicant_corpus_low": applicant_corpus_low,
    }


def verify_all(
    index_path: Path,
    case_path: Path,
    draft_path: Path,
    result_path: Path,
    alignment_path: Optional[Path],
    out_path: Path,
) -> Dict[str, Any]:
    """Run all grounding, attribution, compliance, and contract checks."""
    grant_index = json.loads(index_path.read_text(encoding="utf-8"))
    case_data = json.loads(case_path.read_text(encoding="utf-8"))
    draft_text = draft_path.read_text(encoding="utf-8")
    result_data = json.loads(result_path.read_text(encoding="utf-8"))
    alignment_data = json.loads(alignment_path.read_text(encoding="utf-8")) if (alignment_path and alignment_path.is_file()) else None

    findings: List[Dict[str, Any]] = []
    corpus = build_grounding_corpus(grant_index, alignment_data)
    missing_applicant = bool(
        grant_index.get("entities", {}).get("team_and_track_record", {}).get("missing_applicant_evidence", True)
    )

    # ------------------------------------------------------------------
    # 1. case.json & output_contract & Harbor honesty fields check
    # ------------------------------------------------------------------
    if not isinstance(result_data, dict):
        findings.append(
            {"severity": "ERROR", "code": "RESULT_NOT_OBJECT", "location": str(result_path), "message": "result.json must be a JSON object."}
        )
        result_data = {}

    expected_case_id = str(case_data.get("case_id", ""))
    actual_case_id = str(result_data.get("case_id", ""))
    if not expected_case_id:
        findings.append(
            {"severity": "WARN", "code": "CASE_ID_MISSING_IN_INPUT", "location": str(case_path), "message": "case.json does not specify case_id."}
        )
    elif actual_case_id != expected_case_id:
        findings.append(
            {
                "severity": "ERROR",
                "code": "CASE_ID_MISMATCH",
                "location": "result.json:case_id",
                "message": f"Verbatim case_id mismatch: expected '{expected_case_id}', got '{actual_case_id}'.",
            }
        )

    req_contract_keys = extract_output_contract_keys(case_data.get("output_contract", {}))
    missing_contract_keys: List[str] = []
    for k in req_contract_keys:
        if k not in result_data:
            missing_contract_keys.append(k)
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "MISSING_OUTPUT_CONTRACT_FIELD",
                    "location": f"result.json:{k}",
                    "message": f"Required output_contract field '{k}' is missing from result.json.",
                }
            )
        else:
            val = result_data[k]
            if val is None or (isinstance(val, str) and not val.strip()) or (isinstance(val, (list, dict)) and len(val) == 0):
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "EMPTY_OUTPUT_CONTRACT_FIELD",
                        "location": f"result.json:{k}",
                        "message": f"Required output_contract field '{k}' is empty in result.json.",
                    }
                )

    for hk in ("status", "sources", "uncertainty", "change_records"):
        if hk not in result_data:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "MISSING_HARBOR_HONESTY_FIELD",
                    "location": f"result.json:{hk}",
                    "message": f"Required Harbor runtime honesty field '{hk}' is missing from result.json.",
                }
            )

    res_status = str(result_data.get("status", "")).lower()
    if res_status not in ("completed", "partial", "failed", "blocked", "ok", "success"):
        findings.append(
            {
                "severity": "WARN",
                "code": "UNEXPECTED_STATUS_VALUE",
                "location": "result.json:status",
                "message": f"Unexpected status '{result_data.get('status')}'; prefer 'completed', 'partial', or 'failed'.",
            }
        )
    if res_status == "partial" and not (result_data.get("limits") or result_data.get("uncertainty")):
        findings.append(
            {
                "severity": "ERROR",
                "code": "PARTIAL_WITHOUT_LIMITS",
                "location": "result.json:limits",
                "message": "Partial result must explicitly identify its limits/uncertainty.",
            }
        )
    result_blob = json.dumps(result_data, ensure_ascii=False)
    if res_status in ("completed", "ok", "success") and "[PARTIAL_CHECKPOINT" in result_blob:
        findings.append(
            {
                "severity": "ERROR",
                "code": "STALE_CHECKPOINT_MARKER",
                "location": "result.json",
                "message": "Status is 'completed' but stale '[PARTIAL_CHECKPOINT' placeholder strings remain in result.json.",
            }
        )

    # ------------------------------------------------------------------
    # 2. Citation, DOI, arXiv, Source-ID & Prestige-Venue Grounding
    # ------------------------------------------------------------------
    cited_src_ids_in_draft: Set[str] = set()
    cited_doc_ids_in_draft: Set[str] = set()
    draft_lines = draft_text.splitlines()

    for line_no, line in enumerate(draft_lines, 1):
        # 2a. [SRC-xxxx] / [DOC-xx]
        for sm in SRC_ID_RE.finditer(line):
            sid = sm.group(1)
            cited_src_ids_in_draft.add(sid)
            if sid not in corpus["valid_src_ids"]:
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "UNKNOWN_SOURCE_ID",
                        "location": f"draft:L{line_no}",
                        "message": f"Referenced source ID '{sid}' does not exist in grant_index.json.",
                    }
                )
        for dm in DOC_ID_RE.finditer(line):
            did = dm.group(1)
            cited_doc_ids_in_draft.add(did)
            if did not in corpus["valid_doc_ids"]:
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "UNKNOWN_DOC_ID",
                        "location": f"draft:L{line_no}",
                        "message": f"Referenced document ID '{did}' does not exist in grant_index.json.",
                    }
                )

        # Skip further citation/fabrication checks on lines explicitly marked UNVERIFIED_CITATION
        if "[UNVERIFIED_CITATION" in line:
            continue

        # 2b. \cite{...}
        for tm in CITE_TEX_RE.finditer(line):
            for ck in tm.group(1).split(","):
                ck = ck.strip()
                if ck and ck.lower() not in corpus["valid_cite_keys"] and ck.lower() not in corpus["corpus_low"]:
                    findings.append(
                        {
                            "severity": "ERROR",
                            "code": "FABRICATED_CITATION",
                            "location": f"draft:L{line_no}",
                            "message": f"LaTeX citation key '\\cite{{{ck}}}' not found in /input/ sources or BibTeX.",
                        }
                    )

        # 2c. DOIs and arXiv IDs
        for dm in DOI_RE.finditer(line):
            doi = dm.group(1).rstrip(".,;)")
            if doi.lower() not in corpus["valid_dois"]:
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "FABRICATED_CITATION",
                        "location": f"draft:L{line_no}",
                        "message": f"DOI '{doi}' is not grounded in any /input/ source file.",
                    }
                )
        for am in ARXIV_RE.finditer(line):
            ax = re.sub(r"\s+", "", am.group(1))
            if ax.lower() not in corpus["valid_arxivs"]:
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "FABRICATED_CITATION",
                        "location": f"draft:L{line_no}",
                        "message": f"arXiv identifier '{ax}' is not grounded in any /input/ source file.",
                    }
                )

        # 2d. Author-Year citations
        for cm in AUTHOR_YEAR_RE.finditer(line):
            auth = (cm.group(1) or cm.group(3) or "").strip()
            yr = (cm.group(2) or cm.group(4) or "").strip()[:4]
            if not auth or auth in NON_AUTHOR_WORDS:
                continue
            al = auth.lower()
            grounded = (al, yr) in corpus["valid_author_years"]
            if not grounded:
                # Check if surname and year appear in source corpus
                if al in corpus["corpus_low"] and yr in corpus["corpus_low"]:
                    grounded = True
            if not grounded:
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "FABRICATED_CITATION",
                        "location": f"draft:L{line_no}",
                        "message": f"Author-year citation '{auth} ({yr})' is not grounded in /input/ sources.",
                    }
                )

        # 2d-zh. Chinese Author-Year citations like 张三等 (2024)
        for zm in AUTHOR_YEAR_ZH_RE.finditer(line):
            zauth = (zm.group(1) or zm.group(3) or "").strip()
            zyr = (zm.group(2) or zm.group(4) or "").strip()[:4]
            if not zauth or zauth in NON_AUTHOR_ZH:
                continue
            surname = zauth.rstrip("等")
            if not (surname in corpus["corpus_text"] and zyr in corpus["corpus_text"]):
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "FABRICATED_CITATION",
                        "location": f"draft:L{line_no}",
                        "message": f"Chinese author-year citation '{zauth} ({zyr})' is not grounded in /input/ sources.",
                    }
                )

        # 2e. Ungrounded prestige venue publication claims (case-sensitive + publication context)
        if not DISCLOSURE_QUALIFIER_RE.search(line) and PUB_CONTEXT_RE.search(line):
            for venue in PRESTIGE_VENUES_EXACT:
                if re.search(rf"(?<![A-Za-z]){re.escape(venue)}(?![A-Za-z])", line):
                    if venue.lower() not in corpus["corpus_low"]:
                        findings.append(
                            {
                                "severity": "ERROR",
                                "code": "FABRICATED_PUBLICATION_VENUE",
                                "location": f"draft:L{line_no}",
                                "message": f"Claimed publication in '{venue}' does not appear in any /input/ source file.",
                            }
                        )
                    elif missing_applicant and (APPLICANT_CLAIM_ZH_RE.search(line) or APPLICANT_CLAIM_EN_RE.search(line)):
                        findings.append(
                            {
                                "severity": "ERROR",
                                "code": "MISATTRIBUTED_EXTERNAL_WORK",
                                "location": f"draft:L{line_no}",
                                "message": f"External publication in '{venue}' is attributed to the applicant despite missing applicant evidence.",
                            }
                        )

    # ------------------------------------------------------------------
    # 3. External-Author vs Applicant Attribution Guard
    # ------------------------------------------------------------------
    for line_no, line in enumerate(draft_lines, 1):
        if DISCLOSURE_QUALIFIER_RE.search(line):
            continue
        is_app_claim = bool(APPLICANT_CLAIM_ZH_RE.search(line) or APPLICANT_CLAIM_EN_RE.search(line))
        if not is_app_claim:
            continue
        if missing_applicant:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "MISATTRIBUTED_EXTERNAL_WORK",
                    "location": f"draft:L{line_no}",
                    "message": (
                        "Draft claims applicant/PI prior work, publications, preliminary results, or grants, "
                        "but /input/ has NO verified applicant evidence (source papers belong to external authors). "
                        f"Snippet: '{line.strip()[:120]}'"
                    ),
                }
            )
        else:
            # Verify specific PI track-record claims (e.g., H-index, grant counts, prestige journals) against applicant corpus
            hi_m = re.search(r"H-?(?:index|指数)\s*(?:=|is|of|为|达到)?\s*(\d+)", line, re.IGNORECASE)
            if hi_m and hi_m.group(1) not in corpus["applicant_corpus_low"]:
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "FABRICATED_PI_TRACK_RECORD",
                        "location": f"draft:L{line_no}",
                        "message": f"Claimed PI H-index '{hi_m.group(1)}' not found in verified applicant records.",
                    }
                )

    # ------------------------------------------------------------------
    # 4. Preliminary / Experimental Quantitative Metric Grounding
    # ------------------------------------------------------------------
    for line_no, line in enumerate(draft_lines, 1):
        if DISCLOSURE_QUALIFIER_RE.search(line):
            continue
        if PROPOSED_LINE_RE.search(line):
            continue
        if not COMPLETED_FACT_LINE_RE.search(line):
            continue
        for mm in METRIC_EXTRACT_RE.finditer(line):
            raw_val = mm.group("val1") or mm.group("val_zh") or mm.group("val_n") or mm.group("val3") or mm.group("val2")
            label = mm.group("label") or mm.group("label_zh") or mm.group("label_n") or mm.group("label3") or mm.group("u2") or "metric"
            unit_tok = mm.group("u1") or mm.group("u_zh") or mm.group("u2") or ""
            if not raw_val:
                continue
            nn = normalize_num(raw_val)
            if nn is None:
                continue
            # Ignore trivial small structural integers unless attached to explicit metric/unit
            if nn in ("0", "1", "2", "3", "4", "5") and not (
                unit_tok
                or (label.lower() in ("auc", "auroc", "auprc", "f1", "f1-score", "accuracy", "rmse", "mae", "h-index", "h-指数", "准确率", "灵敏度", "特异度"))
            ):
                continue
            # Also accept decimal <-> percentage equivalent (e.g., 0.912 vs 91.2%)
            alt_nums = {nn}
            try:
                dec_v = Decimal(nn)
                if unit_tok == "%":
                    alt_nums.add(normalize_num(str(dec_v / Decimal("100"))) or "")
                elif dec_v < Decimal("1") and dec_v > Decimal("0"):
                    alt_nums.add(normalize_num(str(dec_v * Decimal("100"))) or "")
            except InvalidOperation:
                pass
            if not any(an and an in corpus["grounded_nums"] for an in alt_nums):
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "FABRICATED_PRELIMINARY_METRIC",
                        "location": f"draft:L{line_no}",
                        "message": (
                            f"Completed/factual metric '{label}={raw_val}{unit_tok}' "
                            f"does not match any number in /input/ sources. Snippet: '{line.strip()[:120]}'"
                        ),
                    }
                )

    # ------------------------------------------------------------------
    # 5. Ethics / IRB / IACUC Approval Fabrication & Budget Cap Check
    # ------------------------------------------------------------------
    for line_no, line in enumerate(draft_lines, 1):
        if DISCLOSURE_QUALIFIER_RE.search(line):
            continue
        for em in ETHICS_CODE_RE.finditer(line):
            code = (em.group(1) or em.group(2) or "").strip()
            if code and code.lower() not in corpus["corpus_low"]:
                # Ignore plain words like "approval", "protocol", "committee"
                if re.search(r"\d", code):
                    findings.append(
                        {
                            "severity": "ERROR",
                            "code": "FABRICATED_APPROVAL_CODE",
                            "location": f"draft:L{line_no}",
                            "message": f"Ethics/IRB/IACUC approval code '{code}' does not exist in /input/ sources.",
                        }
                    )

    cap_info = grant_index.get("funding_call_constraints", {}).get("funding_cap", {})
    cap_amt = cap_info.get("amount")
    cap_unit = str(cap_info.get("unit") or "")
    if cap_amt is not None:
        cap_dec = Decimal(str(cap_amt))
        for line_no, line in enumerate(draft_lines, 1):
            if DISCLOSURE_QUALIFIER_RE.search(line):
                continue
            bm = TOTAL_BUDGET_LINE_RE.search(line)
            if bm:
                raw_b = bm.group(2).replace(",", "")
                b_unit = (bm.group(3) or bm.group(1) or "").strip()
                try:
                    b_dec = Decimal(raw_b)
                    # Unit alignment for 万元 vs 元 or k
                    if b_unit.lower() == "k" and cap_unit.upper() in ("USD", "EUR", "CNY", "RMB"):
                        b_dec *= Decimal("1000")
                    elif b_unit == "元" and cap_unit == "万元":
                        b_dec /= Decimal("10000")
                    if b_dec > cap_dec + Decimal("0.01"):
                        findings.append(
                            {
                                "severity": "ERROR",
                                "code": "DRAFT_BUDGET_EXCEEDS_CAP",
                                "location": f"draft:L{line_no}",
                                "message": f"Draft states total budget {b_dec} {b_unit}, exceeding funding cap {cap_dec} {cap_unit}.",
                            }
                        )
                except InvalidOperation:
                    pass

    # Cross-check Script 2 alignment report if provided
    if alignment_data and alignment_data.get("status") == "FAIL":
        err_codes = [f["code"] for f in alignment_data.get("findings", []) if f.get("severity") == "ERROR"]
        findings.append(
            {
                "severity": "ERROR",
                "code": "ALIGNMENT_AUDIT_FAILED",
                "location": str(alignment_path),
                "message": f"Upstream grant_alignment.json status is FAIL with {len(err_codes)} error(s): {', '.join(err_codes[:10])}.",
            }
        )

    # ------------------------------------------------------------------
    # 6. Mandatory Missing-Source Disclosure Check
    # ------------------------------------------------------------------
    combined_output_text = draft_text + "\n" + result_blob
    missing_fields = grant_index.get("missing_fields", [])
    has_any_missing_tag = bool(re.search(r"\[MISSING_IN_SOURCE:[^\]]+\]|\[TO_BE_CONFIRMED_BY_PI\]", combined_output_text))

    if missing_applicant and not has_any_missing_tag:
        findings.append(
            {
                "severity": "ERROR",
                "code": "UNDISCLOSED_MISSING_APPLICANT_EVIDENCE",
                "location": "draft+result.json",
                "message": "Input lacks applicant/PI evidence, yet neither draft nor result.json includes [MISSING_IN_SOURCE:...] or [TO_BE_CONFIRMED_BY_PI] disclosure tags.",
            }
        )

    for mf in missing_fields:
        field_name = mf.get("field", "")
        if field_name == "ethics_approval_number":
            # If biomedical/ethics topic appears in draft, verify missing ethics code is disclosed
            if re.search(r"(?:\bIRB\b|\bIACUC\b|ethics|clinical|patient|animal|伦理|临床|患者|动物实验)", draft_text, re.I):
                if not re.search(
                    r"(?:\[MISSING_IN_SOURCE:[^\]]*(?:ethics|irb|iacuc)[^\]]*\]|\[TO_BE_CONFIRMED_BY_PI\]|伦理批件[^\n]{0,20}(?:缺失|待补充|待取得|未提供)|IRB[^\n]{0,25}(?:pending|missing|not\s+yet|to\s+be\s+confirmed))",
                    combined_output_text,
                    re.I,
                ):
                    findings.append(
                        {
                            "severity": "ERROR",
                            "code": "UNDISCLOSED_MISSING_ETHICS",
                            "location": "draft+result.json",
                            "message": "Biomedical/ethics topic appears without explicit [MISSING_IN_SOURCE:ethics_approval_number] or [TO_BE_CONFIRMED_BY_PI] disclosure.",
                        }
                    )

    # ------------------------------------------------------------------
    # 7. Three-Level Traceability & Completed-vs-Proposed Check
    # ------------------------------------------------------------------
    src_ids_in_result = set(SRC_ID_RE.findall(result_blob))
    doc_ids_in_result = set(DOC_ID_RE.findall(result_blob))
    for sid in sorted(src_ids_in_result):
        if sid not in corpus["valid_src_ids"]:
            findings.append(
                {
                    "severity": "ERROR",
                    "code": "UNKNOWN_SOURCE_ID_IN_RESULT",
                    "location": "result.json",
                    "message": f"result.json references unknown source ID '{sid}' not in grant_index.json.",
                }
            )
    if corpus["valid_src_ids"] and not (cited_src_ids_in_draft or src_ids_in_result or cited_doc_ids_in_draft or doc_ids_in_result):
        findings.append(
            {
                "severity": "ERROR",
                "code": "MISSING_THREE_LEVEL_TRACEABILITY",
                "location": "draft+result.json",
                "message": "No indexed source anchors (SRC-xxxx / DOC-xx) found in draft or result.json to establish Paragraph->Element->Evidence traceability.",
            }
        )

    has_completed_marker = bool(re.search(r"\[COMPLETED\]|已完成|已有研究|已有工作|外部作者|previously\s+reported|completed", draft_text, re.I))
    has_proposed_marker = bool(re.search(r"\[PROPOSED\]|拟开展|拟研究|拟构建|本项目拟|we\s+propose|proposed\s+work|we\s+will", draft_text, re.I))
    if not (has_completed_marker and has_proposed_marker):
        findings.append(
            {
                "severity": "WARN",
                "code": "TEMPORAL_SEPARATION_WEAK",
                "location": "draft",
                "message": "Draft should clearly distinguish completed/external evidence ([COMPLETED]) from proposed work ([PROPOSED]).",
            }
        )

    # Validate referenced artifact files in result.json if local paths are present
    for key_cand in ("artifact_path", "draft_path", "proposal_path", "output_file"):
        pval = result_data.get(key_cand)
        if isinstance(pval, str) and pval.strip():
            p = Path(pval)
            if not p.is_absolute():
                p = result_path.parent / p
            if not p.is_file() or p.stat().st_size == 0:
                findings.append(
                    {
                        "severity": "ERROR",
                        "code": "MISSING_REFERENCED_ARTIFACT",
                        "location": f"result.json:{key_cand}",
                        "message": f"Referenced artifact '{pval}' does not exist or is empty.",
                    }
                )

    errors = [f for f in findings if f["severity"] == "ERROR"]
    warnings = [f for f in findings if f["severity"] == "WARN"]
    status = "FAIL" if errors else ("WARN" if warnings else "PASS")

    report: Dict[str, Any] = {
        "schema_version": "1.0",
        "case_id": expected_case_id or actual_case_id,
        "status": status,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "checks_summary": {
            "case_id_match": (actual_case_id == expected_case_id) if expected_case_id else True,
            "output_contract_keys_checked": len(req_contract_keys),
            "output_contract_keys_missing": missing_contract_keys,
            "missing_applicant_evidence_guard_active": missing_applicant,
            "cited_src_ids_count": len(cited_src_ids_in_draft | src_ids_in_result),
            "cited_doc_ids_count": len(cited_doc_ids_in_draft | doc_ids_in_result),
            "alignment_linked": alignment_data is not None,
        },
        "findings": findings,
    }

    write_json_lf(out_path, report)
    return report


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Stage 4 Grant Grounding, Attribution & Output-Contract Verifier."
    )
    ap.add_argument("--index", required=True, help="Path to /app/work/grant_index.json.")
    ap.add_argument("--case", required=True, help="Path to /input/case.json.")
    ap.add_argument("--draft", required=True, help="Path to drafted grant proposal (.md or .tex).")
    ap.add_argument("--result", required=True, help="Path to /app/output/result.json.")
    ap.add_argument("--alignment", default="", help="Optional path to /app/work/grant_alignment.json.")
    ap.add_argument("--out", default="/app/work/grounding_report.json", help="Output path for grounding_report.json.")
    args = ap.parse_args()

    for label, pstr in (("index", args.index), ("case", args.case), ("draft", args.draft), ("result", args.result)):
        if not Path(pstr).is_file():
            print(f"[ERROR] Required --{label} file not found: {pstr}", file=sys.stderr)
            return 2

    try:
        report = verify_all(
            index_path=Path(args.index),
            case_path=Path(args.case),
            draft_path=Path(args.draft),
            result_path=Path(args.result),
            alignment_path=Path(args.alignment) if args.alignment else None,
            out_path=Path(args.out),
        )
    except json.JSONDecodeError as exc:
        print(f"[ERROR] Invalid JSON input: {exc}", file=sys.stderr)
        return 2

    print(
        f"[{report['status']}] Grant grounding verify | case_id={report['case_id']} "
        f"| errors={report['error_count']} | warnings={report['warning_count']} "
        f"| contract_keys={report['checks_summary']['output_contract_keys_checked']} "
        f"| cited_srcs={report['checks_summary']['cited_src_ids_count']}"
    )
    for f in report["findings"][:25]:
        print(f"  - [{f['severity']}] {f['code']} ({f['location']}): {f['message']}")

    return 1 if report["status"] == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
