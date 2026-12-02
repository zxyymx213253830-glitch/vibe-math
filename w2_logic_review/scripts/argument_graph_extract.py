#!/usr/bin/env python3
"""Script 1: Deterministic multi-format manuscript ingestion and argument-spine extraction.

Reads /input/case.json, /input/task.md, and all actual source documents under /input/
(PDF, LaTeX, Markdown, TXT, XML/JATS, HTML, DOCX, CSV/TSV, JSON) using a pure Python 3.8+
stdlib baseline with graceful optional accelerators (PyMuPDF, pdfplumber, pypdf, pdftotext,
pdftoppm + tesseract OCR).

Produces:
  - <work_dir>/case_brief.json      : verbatim case_id, output_contract, task checklist, file manifest
  - <work_dir>/argument_index.json  : full sentence/table/figure index + 9-node structural argument spine
                                      with fine-grained locators and epistemic/attribution tags
"""

import argparse
import csv
import hashlib
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from typing import Any, Dict, List, Optional, Tuple


SCHEMA_VERSION = "1.0.0"

SOURCE_EXTENSIONS = {
    ".pdf", ".tex", ".latex", ".md", ".markdown", ".txt", ".text",
    ".xml", ".jats", ".nxml", ".html", ".htm", ".docx", ".csv", ".tsv", ".json"
}

SKIP_FILENAMES = {
    "case.json", "task.md", ".ds_store", "thumbs.db"
}

CANONICAL_SECTION_PATTERNS = [
    ("abstract", re.compile(r"^\s*(?:abstract|summary|摘\s*要|内容提要)\b", re.I)),
    ("introduction", re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:introduction|background\s+and\s+introduction|motivation|引\s*言|绪\s*论|背\s*景)\b", re.I)),
    ("related_work", re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:related\s+work|literature\s+review|prior\s+work|background|相关工作|文献综述|研究现状)\b", re.I)),
    ("methods", re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:method(?:s|ology)?|materials?\s+and\s+methods?|approach|framework|model|experimental\s+design|study\s+design|problem\s+formulation|preliminaries|setup|方法|研究方法|材料与方法|模型|实验设计)\b", re.I)),
    ("experiments", re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:experiments?|experimental\s+(?:setup|evaluation|settings?)|evaluation|implementation|实\s*验|实验设置)\b", re.I)),
    ("results", re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:results?|findings?|empirical\s+results?|experimental\s+results?|main\s+results?|analysis|结\s*果|实验结果|主要发现)\b", re.I)),
    ("limitations", re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:limitations?|threats?\s+to\s+validity|broader\s+impact\s+and\s+limitations?|局限性?|不足与展望|效度威胁)\b", re.I)),
    ("discussion", re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:discussion|general\s+discussion|implications?|讨\s*论|分析与讨论)\b", re.I)),
    ("conclusion", re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:conclusions?|concluding\s+remarks?|summary\s+and\s+conclusions?|结\s*论|总结与展望|结语)\b", re.I)),
    ("appendix", re.compile(r"^\s*(?:appendix|supplementary|supplemental|附\s*录|补充材料)\b", re.I)),
    ("references", re.compile(r"^\s*(?:references|bibliography|works\s+cited|参考文献)\b", re.I)),
]

# Epistemic / attribution patterns
CITED_OTHER_SUBJECT_RE = re.compile(
    r"(?:^\s*(?:[A-Z][a-zA-Z\-]+\s+et\s+al\.?(?:\s*\(\d{4}[a-z]?\)|\s*\[\d+\])?|"
    r"[A-Z][a-zA-Z\-]+\s+and\s+[A-Z][a-zA-Z\-]+\s*\(\d{4}[a-z]?\)|"
    r"(?:prior|previous|earlier|existing|recent)\s+(?:work|studies|research|literature|methods?|authors?)|"
    r"according\s+to\s+(?:[A-Z][a-zA-Z\-]+|\[\d+\]|prior|previous)|"
    r"as\s+(?:reported|shown|argued|claimed|noted)\s+by\s+|"
    r"in\s+contrast\s+to\s+(?:[A-Z][a-zA-Z\-]+|\[\d+\]|prior)|"
    r"(?:前人|既往|已有|先前)(?:研究|文献|工作|学者)|文献\s*\[\d+\]|根据\s*[\u4e00-\u9fffA-Za-z]+\s*(?:等)?(?:的)?(?:研究|观点|报告))"
    r")",
    re.I,
)

AUTHOR_SELF_RE = re.compile(
    r"\b(?:we|our|ours|this\s+(?:study|paper|work|article|analysis|experiment|method|model|approach)|"
    r"the\s+proposed\s+(?:method|model|framework|approach|system|algorithm)|"
    r"here\s+we)\b|(?:本文|本研究|我们|所提(?:方法|模型|框架))",
    re.I,
)

AUTHOR_CONTRAST_OVERRIDE_RE = re.compile(
    r"(?:\b(?:however|but|whereas|yet|in\s+contrast|conversely)\b.*?"
    r"\b(?:we|our|this\s+(?:study|paper|work))\s+(?:show|shows|showed|find|finds|found|observe|observes|observed|"
    r"demonstrate|demonstrates|propose|proposes|report|reports|achieve|achieves|measure|measures|obtain|obtains)\b|"
    r"(?:然而|但是|相反).*?(?:本文|本研究|我们)(?:发现|表明|证明|提出|测得|观察到))",
    re.I,
)

HYPOTHETICAL_RE = re.compile(
    r"\b(?:suppose\s+that|suppose\s+a|assuming\s+(?:that|for\s+the\s+sake)|if\s+we\s+assume|"
    r"under\s+the\s+(?:idealized|simplifying|theoretical|working|following)\s+assumption|"
    r"for\s+the\s+sake\s+of\s+argument|in\s+a\s+hypothetical|thought\s+experiment|"
    r"counterfactual(?:ly)?|hypothetically|as\s+a\s+toy\s+example|"
    r"were\s+this\s+to\s+hold|if\s+one\s+assumes)\b|"
    r"(?:若假定|如果假设|在理想假设下|假设情形|反事实情形|作为思想实验|不妨假设|假定存在)",
    re.I,
)

INTENTIONAL_CONTROL_RE = re.compile(
    r"\b(?:negative\s+control|positive\s+control|control\s+group|sham\s+(?:group|control|treatment)|"
    r"placebo(?:\s+group|\s+arm|\s+control)?|ablated?\s+(?:variant|version|baseline|model)|"
    r"ablation\s+(?:study|variant|without)|without\s+(?:the\s+)?(?:proposed|module|regularization|gating|attention)|"
    r"w/o\s+[A-Za-z0-9_\-]+|dummy\s+baseline|random\s+baseline|null\s+control|sanity\s+check)\b|"
    r"(?:阴性对照|阳性对照|对照组|安慰剂组|假手术组|消融(?:实验|变体|对照)|去除该模块|作为对照)",
    re.I,
)

LIMITATION_CAVEAT_RE = re.compile(
    r"\b(?:limitation(?:s)?|caveat(?:s)?|threat(?:s)?\s+to\s+validity|"
    r"cannot\s+(?:establish|infer|prove|confirm)\s+(?:causality|causal|a\s+causal)|"
    r"does\s+not\s+(?:prove|establish|imply)\s+(?:causality|causation|causal)|"
    r"should\s+be\s+interpreted\s+with\s+caution|restricted\s+to|limited\s+to|"
    r"only\s+(?:evaluated|tested|validated|measured|observed)\s+(?:on|in)|"
    r"remains?\s+(?:for|as)\s+future\s+work|beyond\s+the\s+scope\s+of|"
    r"we\s+do\s+not\s+claim\s+(?:causality|universality|generalization)|"
    r"non-causal|associational\s+only|cannot\s+rule\s+out\s+confound)\b|"
    r"(?:局限性?|不足之处|无法确立因果|不能直接推断因果|不能证明因果|仅在单一|仅适用于|留待未来工作|超出本文范围|需谨慎解读|尚不能排除混杂)",
    re.I,
)

CAUSAL_STRONG_RE = re.compile(
    r"\b(?:causes?|caused|causing|causally\s+(?:drives?|determines?|increases?|reduces?|improves?|affects?|leads?)|"
    r"proves?\s+that|proven\s+to|establishes?\s+(?:a\s+)?causal|establishes?\s+that|"
    r"directly\s+(?:causes?|drives?|leads?\s+to|triggers?|induces?|determines?)|"
    r"definitively\s+(?:shows?|demonstrates?|proves?|establishes?)|"
    r"confirms?\s+(?:a\s+)?causal|solely\s+(?:due\s+to|caused\s+by|driven\s+by)|"
    r"is\s+the\s+direct\s+cause\s+of|leads?\s+directly\s+to|produces?\s+a\s+causal)\b|"
    r"(?:证明了|证实了.*因果|直接导致了?|确立了.*因果|必然引起|因果决定|唯一原因是)",
    re.I,
)

CAUSAL_NEGATION_RE = re.compile(
    r"\b(?:not\s+(?:prove|establish|demonstrate|confirm|imply|indicate|show)\s+(?:a\s+)?(?:causal|causation|causality)|"
    r"cannot\s+(?:prove|establish|infer|conclude)\s+(?:a\s+)?(?:causal|causation|causality)|"
    r"no\s+causal|non-causal|rather\s+than\s+causal|without\s+claiming\s+causality|"
    r"does\s+not\s+cause|did\s+not\s+cause)\b|"
    r"(?:不能证明因果|无法证明因果|并非因果|不构成因果|并未导致)",
    re.I,
)

UNIVERSAL_STRONG_RE = re.compile(
    r"\b(?:universally|in\s+all\s+(?:cases|settings|scenarios|domains|populations|environments|benchmarks|tasks)|"
    r"across\s+all\s+(?:domains|datasets|benchmarks|populations|tasks|metrics|settings|modalities|clinical\s+populations)|"
    r"generalizes?\s+to\s+(?:all|any|every)|for\s+any\s+(?:domain|dataset|task|population|model|distribution)|"
    r"always\s+(?:outperforms?|achieves?|guarantees?|ensures?|eliminates?)|"
    r"completely\s+(?:eliminates?|solves?|removes?)|"
    r"(?:zero|no)\s+(?:accuracy\s+)?(?:degradation|loss|drop|overhead|penalty)|"
    r"without\s+any\s+(?:degradation|loss|drop|accuracy\s+loss|performance\s+drop)|"
    r"strictly\s+(?:superior|outperforms?|dominates?)\s+(?:all|every)|"
    r"unconditionally\s+(?:holds?|valid|optimal|superior))\b|"
    r"(?:普适于所有|适用于任何|在所有(?:场景|数据集|领域|指标|人群)下?|全面优于所有|零(?:退化|损失|精度下降)|无任何(?:性能|精度)(?:下降|损失)|完全消除|无条件成立)",
    re.I,
)

CORRELATIONAL_HEDGED_RE = re.compile(
    r"\b(?:associated\s+with|correlated\s+with|correlates?\s+with|correlation\s+between|"
    r"co-occurs?\s+with|linked\s+to|observational|cross-sectional|retrospective|"
    r"suggests?\s+that|may\s+(?:indicate|reflect|be\s+associated|contribute|suggest)|"
    r"might\s+|could\s+(?:be|reflect|indicate)|appears?\s+to|consistent\s+with|"
    r"preliminary\s+evidence|tentatively|r\s*=\s*[\-\+]?0?\.\d+|rho\s*=\s*[\-\+]?0?\.\d+|"
    r"spearman|pearson)\b|"
    r"(?:显著相关|呈正相关|呈负相关|相关性|关联|观察性|横断面|回顾性|提示可能|初步表明|可能反映|与.*相关联)",
    re.I,
)

COMPARATIVE_DIRECTIONAL_RE = re.compile(
    r"\b(?:faster|slower|quicker|speedup|superior\s+efficiency|more\s+efficient|higher\s+efficiency|"
    r"reduces?\s+(?:runtime|latency|inference\s+time|memory|cost|error|loss)|"
    r"lower\s+(?:runtime|latency|cost|overhead|error|loss)|"
    r"higher\s+(?:accuracy|precision|recall|f1|auc|throughput|performance)|"
    r"outperforms?|surpasses?|beats?|improves?\s+(?:over|upon|accuracy|efficiency|speed)|"
    r"degrades?|drops?\s+by|increases?\s+(?:runtime|latency|overhead))\b|"
    r"(?:更快|更高效|效率更优|降低(?:延迟|耗时|时间|开销|误差)|提升(?:准确率|精度|效率|速度)|优于|超过|性能下降|耗时增加)",
    re.I,
)

RESEARCH_QUESTION_RE = re.compile(
    r"(?:\bRQ\s*\d+\b|\bQ\s*\d+\s*[:\.\)]|\bresearch\s+question(?:s)?\b|"
    r"\bwe\s+(?:investigate|examine|explore|study|address|ask|test|evaluate)\s+whether\b|"
    r"\b(?:our|the)\s+(?:first|second|third|primary|main|key)?\s*(?:goal|objective|aim|question)\s+is\s+to\b|"
    r"\bthis\s+(?:paper|study|work)\s+(?:investigates?|examines?|answers?|addresses?|aims?\s+to)\b|"
    r"(?:研究问题\s*\d*|本文旨在(?:探究|研究|回答|解决)|问题\s*\d+\s*[：:]))",
    re.I,
)

HYPOTHESIS_RE = re.compile(
    r"(?:\bH\s*\d+\s*[:\.\)]|\bhypothesis\s*\d*\b|\bwe\s+hypothesize\s+that\b|"
    r"\bwe\s+predict\s+that\b|\bwe\s+posit\s+that\b|"
    r"(?:假设\s*H?\d*\s*[：:]|我们假设|本文提出如下假设))",
    re.I,
)

CONTRIBUTION_RE = re.compile(
    r"(?:\b(?:our|the)\s+(?:main|key|primary|major)?\s*contributions?\s+(?:are|include|can\s+be\s+summarized)\b|"
    r"\bwe\s+(?:make|present|offer)\s+(?:the\s+following\s+)?(?:\w+\s+)?contributions?\b|"
    r"\b(?:first|second|third|finally),?\s+we\s+(?:propose|introduce|present|prove|provide|release|demonstrate|design|develop|conduct|establish)\b|"
    r"^\s*(?:\(\d+\)|\d+\)|\-\s+|\*\s+|•\s+)\s*(?:we\s+)?(?:propose|introduce|present|prove|provide|release|demonstrate|design|develop|derive|establish|conduct)\b|"
    r"(?:本文的主要贡献|主要贡献包括|首先，我们提出|其次，我们证明|第三，我们构建|最后，我们验证))",
    re.I,
)

METHOD_ASSUMPTION_RE = re.compile(
    r"(?:\b(?:we\s+)?assum(?:e|ing|ption(?:s)?)\s+(?:that|of)?\b|"
    r"\bunder\s+the\s+(?:assumption|condition|regime|constraint|setting)\s+of\b|"
    r"\bsubject\s+to\b|\brequir(?:es?|ing)\s+(?:that|clean|labeled|iid|i\.i\.d\.|stationary|convex|linear|gaussian)\b|"
    r"\b(?:observational|cross-sectional|retrospective|case-control|randomized\s+controlled|rct|double-blind|interventional|synthetic|simulation)\s+(?:study|design|cohort|data|trial|benchmark|experiment)\b|"
    r"\bonly\s+(?:on|in|for)\s+(?:a\s+single|one|the)\s+(?:dataset|benchmark|species|cohort|domain|language|hospital|center)\b|"
    r"(?:假设前提|建模假设|前提条件|假设噪声服从|独立同分布|在.*条件下|观察性研究|横断面设计|回顾性队列|随机对照试验|仅在.*数据集上))",
    re.I,
)

DISCOURSE_MARKERS = {
    "causal_connective": re.compile(
        r"\b(?:therefore|thus|hence|consequently|accordingly|as\s+a\s+result|it\s+follows\s+that|this\s+proves|which\s+causes)\b|"
        r"(?:因此|故而|由此可见|从而导致|这证明了)",
        re.I,
    ),
    "contrastive": re.compile(
        r"\b(?:however|nevertheless|nonetheless|in\s+contrast|on\s+the\s+other\s+hand|conversely|whereas|yet)\b|"
        r"(?:然而|但是|相反|相比之下|不过)",
        re.I,
    ),
    "concessive": re.compile(
        r"\b(?:although|though|even\s+though|despite|in\s+spite\s+of|while\s+acknowledging)\b|"
        r"(?:尽管|虽然|即使)",
        re.I,
    ),
    "hedging": re.compile(
        r"\b(?:may|might|could|suggests?|appears?\s+to|potentially|likely|preliminary|tentatively)\b|"
        r"(?:可能|或许|提示|初步|倾向于)",
        re.I,
    ),
    "circular_cue": re.compile(
        r"\b(?:by\s+definition\s+.*(?:therefore|thus|proves?|shows?)|"
        r"because\s+it\s+(?:inherently|intrinsically|by\s+construction|by\s+definition)\s+(?:is|guarantees?|ensures?)|"
        r"as\s+assumed\s+.*(?:therefore|thus|hence|proves?|confirms?)|"
        r"since\s+our\s+metric\s+(?:directly\s+)?defines?\s+|"
        r"proves?\s+.*\s+because\s+.*\s+(?:assumed|defined)\s+to\s+be)\b|"
        r"(?:根据定义.*因此证明|由于其本身即定义为.*所以必然|由前述假设.*从而证明该假设)",
        re.I,
    ),
}

SCOPE_QUALIFIER_PATTERNS = [
    ("single_dataset", re.compile(r"\b(?:single\s+dataset|one\s+dataset|only\s+on\s+[A-Z][A-Za-z0-9\-]+|evaluated\s+solely\s+on|tested\s+exclusively\s+on)\b|(?:单一数据集|仅在[^\s，。]+数据集)", re.I)),
    ("single_species_or_cohort", re.compile(r"\b(?:in\s+mice|murine\s+model|in\s+vitro|single\s+hospital|single-center|college\s+students|undergraduate\s+volunteers|small\s+cohort)\b|(?:小鼠模型|体外实验|单中心|单一医院|在校大学生)", re.I)),
    ("small_sample", re.compile(r"\b(?:n\s*=\s*(?:[1-9]|[12]\d)\b|small\s+sample\s+size|pilot\s+sample)\b|(?:小样本|样本量较小)", re.I)),
    ("synthetic_or_simulated", re.compile(r"\b(?:synthetic\s+(?:data|benchmark|environment)|simulated\s+(?:data|environment)|toy\s+(?:model|problem))\b|(?:合成数据|仿真环境|模拟实验)", re.I)),
    ("mathematical_assumption", re.compile(r"\b(?:gaussian\s+noise|i\.i\.d\.|independent\s+and\s+identically|convex(?:ity)?|linear(?:ity)?|stationary|noiseless|clean\s+labels|known\s+graph|balanced\s+classes|low-dimensional)\b|(?:高斯噪声|独立同分布|凸目标|线性假设|平稳过程|无噪|干净标签)", re.I)),
    ("observational_design", re.compile(r"\b(?:observational|cross-sectional|retrospective|correlational|case-control|unrandomized|non-randomized|survey\s+data)\b|(?:观察性|横断面|回顾性|相关性分析|非随机|问卷调查)", re.I)),
    ("interventional_design", re.compile(r"\b(?:randomized\s+controlled\s+trial|rct\b|double-blind|interventional\s+study|random\s+assignment|causal\s+intervention|ab\s+test|a/b\s+test|do-calculus|instrumental\s+variable)\b|(?:随机对照|双盲|干预实验|随机分组|工具变量)", re.I)),
]

NUMERIC_TOKEN_RE = re.compile(
    r"(?:(?:[Nn]\s*=\s*\d[\d,]*)|"
    r"(?:[pP]\s*[<=>≤≥]\s*0?\.\d+(?:e[\-\+]?\d+)?)|"
    r"(?:[rR]\s*=\s*[\-\+]?0?\.\d+)|"
    r"(?:[\-\+]?\d+(?:\.\d+)?\s*(?:%|ms|s|sec|seconds|min|hours|h|MB|GB|KB|FLOPs|GFLOPs|MFLOPs|x|×|pp|pts|dB|Hz|kHz|MHz|GHz))|"
    r"(?:\b\d+(?:\.\d+)?\b))"
)

CITATION_BRACKET_RE = re.compile(r"\[(\d+(?:\s*[\-,–]\s*\d+)*)\]")
CITATION_LATEX_RE = re.compile(r"\\cite[pt]?\{([^}]+)\}")
CITATION_AUTHOR_YEAR_RE = re.compile(r"\(([A-Z][a-zA-Z\-]+(?:\s+et\s+al\.?|\s+&\s+[A-Z][a-zA-Z\-]+)?,\s*\d{4}[a-z]?(?:;\s*[A-Z][a-zA-Z\-]+(?:\s+et\s+al\.?)?,\s*\d{4}[a-z]?)*)\)")

GARBLE_CID_RE = re.compile(r"\(cid:\d+\)")
GARBLE_PUA_RE = re.compile(r"[\uE000-\uF8FF]")
TRUNCATION_CUE_RE = re.compile(r"(?:\[\s*TRUNCATED\s*\]|\[\s*OMITTED\s*\]|\[TEXT\s+TRUNCATED\]|\.\.\.\s*truncated\b|【已截断】|内容截断)", re.I)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def canonicalize_section(title: str) -> str:
    t = title.strip().strip("#").strip()
    for role, pat in CANONICAL_SECTION_PATTERNS:
        if pat.search(t):
            return role
    return "other"


def detect_garble(text: str) -> Dict[str, Any]:
    cid_hits = len(GARBLE_CID_RE.findall(text))
    pua_hits = len(GARBLE_PUA_RE.findall(text))
    repl_hits = text.count("\ufffd")
    non_print = sum(1 for ch in text if ord(ch) < 32 and ch not in "\n\r\t\f")
    is_garbled = (cid_hits >= 2) or (pua_hits >= 5) or (repl_hits >= 5) or (len(text) > 50 and non_print / max(len(text), 1) > 0.05)
    return {
        "is_garbled": is_garbled,
        "cid_hits": cid_hits,
        "pua_hits": pua_hits,
        "replacement_chars": repl_hits,
        "control_chars": non_print,
    }


def _extract_pdf_stdlib_fallback(path: str) -> Tuple[List[str], str]:
    """Minimal pure-stdlib PDF text extractor for uncompressed/FlateDecode streams.

    Handles simple PDFs in zero-dependency environments and cleanly reports failure
    for encrypted/complex PDFs without crashing.
    """
    raw = open(path, "rb").read()
    if not raw.startswith(b"%PDF"):
        raise ValueError("File does not start with %PDF header")

    pages_text: List[str] = []
    # Find stream ... endstream blocks
    stream_re = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)
    extracted_chunks: List[str] = []
    for m in stream_re.finditer(raw):
        data = m.group(1)
        # Try zlib decompression if FlateDecode
        decoded_stream = None
        for candidate in (data, data.strip()):
            try:
                decoded_stream = zlib.decompress(candidate)
                break
            except Exception:
                pass
        if decoded_stream is None:
            decoded_stream = data
        try:
            s = decoded_stream.decode("latin-1", errors="ignore")
        except Exception:
            continue
        if "BT" not in s and "Tj" not in s and "TJ" not in s:
            continue
        # Extract literal strings (...) before Tj or inside [...] TJ
        pieces: List[str] = []
        for tj in re.finditer(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj", s):
            txt = tj.group(1)
            txt = txt.replace(r"\(", "(").replace(r"\)", ")").replace(r"\\", "\\").replace(r"\n", "\n")
            pieces.append(txt)
        for tja in re.finditer(r"\[(.*?)\]\s*TJ", s, re.S):
            inner = tja.group(1)
            parts = []
            for lit in re.finditer(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)", inner):
                t = lit.group(1).replace(r"\(", "(").replace(r"\)", ")").replace(r"\\", "\\")
                parts.append(t)
            if parts:
                pieces.append("".join(parts))
        if pieces:
            extracted_chunks.append("\n".join(pieces))

    if not extracted_chunks:
        # Check if PDF declares pages at all
        page_count = len(re.findall(rb"/Type\s*/Page\b", raw))
        if page_count > 0:
            return [""] * page_count, "stdlib_pdf_empty_or_scanned"
        raise ValueError("No readable PDF text streams or page objects found")

    pages_text = extracted_chunks
    return pages_text, "stdlib_pdf_stream_fallback"


def _ocr_pdf_page(pdf_path: str, page_num_1based: int, ocr_lang: str) -> Optional[str]:
    pdftoppm = shutil.which("pdftoppm")
    tesseract = shutil.which("tesseract")
    if not pdftoppm or not tesseract:
        return None
    with tempfile.TemporaryDirectory() as td:
        prefix = os.path.join(td, "page")
        try:
            subprocess.run(
                [pdftoppm, "-png", "-r", "200", "-f", str(page_num_1based), "-l", str(page_num_1based), pdf_path, prefix],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
            pngs = sorted(f for f in os.listdir(td) if f.endswith(".png"))
            if not pngs:
                return None
            img = os.path.join(td, pngs[0])
            res = subprocess.run(
                [tesseract, img, "stdout", "-l", ocr_lang],
                capture_output=True,
                text=True,
                timeout=45,
            )
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout
            # Fallback to default eng if chi_sim language pack unavailable
            if ocr_lang != "eng":
                res2 = subprocess.run(
                    [tesseract, img, "stdout", "-l", "eng"],
                    capture_output=True,
                    text=True,
                    timeout=45,
                )
                if res2.returncode == 0 and res2.stdout.strip():
                    return res2.stdout
        except Exception:
            return None
    return None


def extract_pdf(path: str, max_ocr_pages: int = 20, ocr_lang: str = "eng+chi_sim") -> Dict[str, Any]:
    pages: List[str] = []
    backend = "none"
    errors: List[str] = []

    # Backend 1: PyMuPDF (fitz)
    try:
        import fitz  # type: ignore
        doc = fitz.open(path)
        pages = [doc[i].get_text("text") or "" for i in range(len(doc))]
        doc.close()
        backend = "pymupdf"
    except Exception as e:
        errors.append(f"pymupdf: {e}")

    # Backend 2: pdfplumber
    if backend == "none":
        try:
            import pdfplumber  # type: ignore
            with pdfplumber.open(path) as pdf:
                pages = [(p.extract_text() or "") for p in pdf.pages]
            backend = "pdfplumber"
        except Exception as e:
            errors.append(f"pdfplumber: {e}")

    # Backend 3: pypdf / PyPDF2
    if backend == "none":
        for mod_name in ("pypdf", "PyPDF2"):
            try:
                mod = __import__(mod_name)
                reader = mod.PdfReader(path)
                pages = [(p.extract_text() or "") for p in reader.pages]
                backend = mod_name
                break
            except Exception as e:
                errors.append(f"{mod_name}: {e}")

    # Backend 4: pdftotext CLI
    if backend == "none" and shutil.which("pdftotext"):
        try:
            res = subprocess.run(
                ["pdftotext", "-layout", path, "-"],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if res.returncode == 0:
                raw_txt = res.stdout
                pages = raw_txt.split("\f")
                if pages and not pages[-1].strip():
                    pages.pop()
                backend = "pdftotext"
            else:
                errors.append(f"pdftotext rc={res.returncode}: {res.stderr.strip()[:200]}")
        except Exception as e:
            errors.append(f"pdftotext: {e}")

    # Backend 5: pure stdlib fallback
    if backend == "none":
        try:
            pages, backend = _extract_pdf_stdlib_fallback(path)
        except Exception as e:
            errors.append(f"stdlib_pdf: {e}")
            return {
                "ok": False,
                "backend": "failed",
                "error": "; ".join(errors),
                "pages": [],
                "ocr_pages": [],
                "empty_pages": [],
                "garbled_pages": [],
            }

    ocr_pages: List[int] = []
    empty_pages: List[int] = []
    garbled_pages: List[Dict[str, Any]] = []
    ocr_used = 0

    for idx, txt in enumerate(pages):
        pno = idx + 1
        non_ws = len(re.sub(r"\s+", "", txt))
        if non_ws < 40:
            if ocr_used < max_ocr_pages:
                ocr_txt = _ocr_pdf_page(path, pno, ocr_lang)
                if ocr_txt and len(re.sub(r"\s+", "", ocr_txt)) >= 40:
                    pages[idx] = ocr_txt
                    ocr_pages.append(pno)
                    ocr_used += 1
                    txt = ocr_txt
                    non_ws = len(re.sub(r"\s+", "", txt))
            if non_ws < 40:
                empty_pages.append(pno)
        g = detect_garble(txt)
        if g["is_garbled"]:
            garbled_pages.append({"page": pno, **g})

    return {
        "ok": True,
        "backend": backend,
        "error": None,
        "pages": pages,
        "ocr_pages": ocr_pages,
        "empty_pages": empty_pages,
        "garbled_pages": garbled_pages,
    }


def extract_docx(path: str) -> Dict[str, Any]:
    try:
        with zipfile.ZipFile(path, "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        lines: List[str] = []
        for elem in root.iter():
            tag = elem.tag.split("}")[-1]
            if tag == "p":
                texts = [t.text for t in elem.iter() if t.tag.split("}")[-1] == "t" and t.text]
                if texts:
                    lines.append("".join(texts))
        return {"ok": True, "backend": "stdlib_docx_xml", "pages": ["\n".join(lines)], "error": None}
    except Exception as e:
        return {"ok": False, "backend": "failed", "pages": [], "error": f"docx parse error: {e}"}


def extract_xml_jats(path: str) -> Dict[str, Any]:
    try:
        raw = open(path, "r", encoding="utf-8", errors="replace").read()
        root = ET.fromstring(raw)
        blocks: List[str] = []

        def local(tag: str) -> str:
            return tag.split("}")[-1].lower()

        def walk(el: ET.Element, depth: int = 0) -> None:
            t = local(el.tag)
            if t in ("article-title", "title"):
                txt = normalize_ws("".join(el.itertext()))
                if txt:
                    prefix = "#" * min(max(depth, 1), 3)
                    blocks.append(f"{prefix} {txt}")
                return
            if t == "abstract":
                blocks.append("## Abstract")
                for child in el:
                    walk(child, depth + 1)
                return
            if t == "p":
                txt = normalize_ws("".join(el.itertext()))
                if txt:
                    blocks.append(txt)
                return
            if t == "table-wrap":
                lbl = ""
                cap = ""
                rows_md: List[str] = []
                for child in el.iter():
                    ct = local(child.tag)
                    if ct == "label" and not lbl:
                        lbl = normalize_ws("".join(child.itertext()))
                    elif ct == "caption" and not cap:
                        cap = normalize_ws("".join(child.itertext()))
                    elif ct == "tr":
                        cells = [normalize_ws("".join(c.itertext())) for c in child if local(c.tag) in ("th", "td")]
                        if cells:
                            rows_md.append("| " + " | ".join(cells) + " |")
                if lbl or cap:
                    blocks.append(f"{lbl}: {cap}".strip(": "))
                if rows_md:
                    if len(rows_md) >= 1:
                        ncols = rows_md[0].count("|") - 1
                        rows_md.insert(1, "| " + " | ".join(["---"] * max(ncols, 1)) + " |")
                    blocks.extend(rows_md)
                return
            for child in el:
                walk(child, depth + (1 if t == "sec" else 0))

        walk(root, 1)
        text = "\n\n".join(blocks)
        if not text.strip():
            text = normalize_ws("".join(root.itertext()))
        return {"ok": True, "backend": "stdlib_xml_jats", "pages": [text], "error": None}
    except Exception as e:
        return {"ok": False, "backend": "failed", "pages": [], "error": f"xml parse error: {e}"}


def extract_html(path: str) -> Dict[str, Any]:
    try:
        raw = open(path, "r", encoding="utf-8", errors="replace").read()
        raw = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", raw, flags=re.I | re.S)
        raw = re.sub(r"<h([1-4])[^>]*>(.*?)</h\1>", lambda m: "\n" + "#" * int(m.group(1)) + " " + re.sub(r"<[^>]+>", "", m.group(2)) + "\n", raw, flags=re.I | re.S)
        raw = re.sub(r"</?(?:p|div|br|li|tr)[^>]*>", "\n", raw, flags=re.I)
        raw = re.sub(r"<[^>]+>", " ", raw)
        text = html.unescape(raw)
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
        clean = "\n".join(ln for ln in lines if ln)
        return {"ok": True, "backend": "stdlib_html", "pages": [clean], "error": None}
    except Exception as e:
        return {"ok": False, "backend": "failed", "pages": [], "error": f"html parse error: {e}"}


def extract_csv_tsv(path: str) -> Dict[str, Any]:
    try:
        delim = "\t" if path.lower().endswith(".tsv") else ","
        with open(path, "r", encoding="utf-8", errors="replace", newline="") as f:
            rows = list(csv.reader(f, delimiter=delim))
        if not rows:
            return {"ok": False, "backend": "stdlib_csv", "pages": [], "error": "empty csv/tsv file"}
        header = rows[0]
        md_lines = [
            f"Table ({os.path.basename(path)}):",
            "| " + " | ".join(c.strip() for c in header) + " |",
            "| " + " | ".join(["---"] * len(header)) + " |",
        ]
        for r in rows[1:]:
            padded = r + [""] * max(0, len(header) - len(r))
            md_lines.append("| " + " | ".join(c.strip() for c in padded[:len(header)]) + " |")
        return {"ok": True, "backend": "stdlib_csv", "pages": ["\n".join(md_lines)], "error": None}
    except Exception as e:
        return {"ok": False, "backend": "failed", "pages": [], "error": f"csv parse error: {e}"}


def extract_json_document(path: str) -> Dict[str, Any]:
    try:
        data = json.load(open(path, "r", encoding="utf-8"))
        lines: List[str] = []

        def render(obj: Any, heading: Optional[str] = None) -> None:
            if isinstance(obj, str):
                if heading:
                    lines.append(f"## {heading}")
                lines.append(obj)
            elif isinstance(obj, list):
                if heading:
                    lines.append(f"## {heading}")
                for idx, item in enumerate(obj):
                    if isinstance(item, str):
                        lines.append(item)
                    elif isinstance(item, dict):
                        title = item.get("title") or item.get("heading") or item.get("section") or item.get("name")
                        if title:
                            lines.append(f"## {title}")
                        for k in ("text", "content", "body", "abstract", "paragraphs"):
                            if k in item:
                                render(item[k])
                        if not any(k in item for k in ("text", "content", "body", "abstract", "paragraphs")):
                            lines.append(json.dumps(item, ensure_ascii=False))
            elif isinstance(obj, dict):
                for k, v in obj.items():
                    if k.lower() in ("title", "abstract", "introduction", "methods", "results", "discussion", "conclusion", "limitations", "references", "sections", "paragraphs", "body", "text", "content", "manuscript", "paper"):
                        render(v, None if k.lower() in ("sections", "paragraphs", "body", "text", "content", "manuscript", "paper") else k.replace("_", " ").title())
                    elif isinstance(v, (str, list)) and len(str(v)) > 40:
                        render(v, k.replace("_", " ").title())

        render(data)
        if not lines:
            lines.append(json.dumps(data, ensure_ascii=False, indent=2))
        return {"ok": True, "backend": "stdlib_json_doc", "pages": ["\n\n".join(lines)], "error": None}
    except Exception as e:
        return {"ok": False, "backend": "failed", "pages": [], "error": f"json parse error: {e}"}


def _strip_latex_commands(s: str) -> str:
    # Keep text inside common inline macros
    s = re.sub(r"\\(?:textbf|textit|emph|texttt|textrm|underline|text|mathrm|mathbf)\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"\\label\{[^}]*\}", "", s)
    s = re.sub(r"\\(?:ref|eqref|autoref)\{([^}]*)\}", r"[\1]", s)
    # Preserve citations in bracket form so citation extractor picks them up
    s = re.sub(r"\\cite[pt]?\{([^}]*)\}", r"[\1]", s)
    s = re.sub(r"\\footnote\{([^{}]*)\}", r" (\1)", s)
    s = re.sub(r"\\(?:hline|toprule|midrule|bottomrule|centering|noindent|medskip|bigskip|smallskip)\b", "", s)
    s = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", "", s)
    s = s.replace("{", "").replace("}", "").replace("~", " ")
    return normalize_ws(s)


def preprocess_latex_to_structured_lines(raw_text: str) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Convert LaTeX to clean markdown-like lines while extracting tabular tables accurately."""
    # Remove unescaped comments line-by-line while preserving line count awareness
    clean_lines: List[str] = []
    for ln in raw_text.splitlines():
        ln_nc = re.sub(r"(?<!\\)%.*$", "", ln)
        clean_lines.append(ln_nc)
    text = "\n".join(clean_lines)

    # Extract tables before stripping commands
    latex_tables: List[Dict[str, Any]] = []
    tbl_counter = 0

    def repl_table(m: re.Match) -> str:
        nonlocal tbl_counter
        tbl_counter += 1
        block = m.group(0)
        start_line = text[:m.start()].count("\n") + 1
        end_line = text[:m.end()].count("\n") + 1
        cap_m = re.search(r"\\caption\{([^}]*(?:\{[^}]*\}[^}]*)*)\}", block, re.S)
        caption = _strip_latex_commands(cap_m.group(1)) if cap_m else f"Table {tbl_counter}"
        lbl_m = re.search(r"\\label\{([^}]+)\}", block)
        label = lbl_m.group(1) if lbl_m else f"Table {tbl_counter}"
        tab_m = re.search(r"\\begin\{tabular\*?\}(?:\{[^}]*\})*\{[^}]*\}(.*?)\\end\{tabular\*?\}", block, re.S)
        headers: List[str] = []
        rows: List[List[str]] = []
        if tab_m:
            body = tab_m.group(1)
            raw_rows = re.split(r"\\\\(?:\[[^\]]*\])?", body)
            for rr in raw_rows:
                rr_clean = re.sub(r"\\(?:hline|toprule|midrule|bottomrule|cline\{[^}]*\})", "", rr).strip()
                if not rr_clean or "&" not in rr_clean:
                    continue
                cells = [_strip_latex_commands(c) for c in rr_clean.split("&")]
                if any(cells):
                    if not headers:
                        headers = cells
                    else:
                        rows.append(cells)
        latex_tables.append({
            "label": label,
            "caption": caption,
            "headers": headers,
            "rows": rows,
            "line_start": start_line,
            "line_end": end_line,
        })
        # Emit a clean caption placeholder line
        return f"\nTable {tbl_counter}: {caption}\n"

    text = re.sub(r"\\begin\{table\*?\}.*?\\end\{table\*?\}", repl_table, text, flags=re.S)

    # Convert title, abstract, sections
    text = re.sub(r"\\title\{([^}]*(?:\{[^}]*\}[^}]*)*)\}", lambda m: "\n# " + _strip_latex_commands(m.group(1)) + "\n", text, flags=re.S)
    text = re.sub(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", lambda m: "\n## Abstract\n" + m.group(1) + "\n", text, flags=re.S)
    text = re.sub(r"\\section\*?\{([^}]*)\}", lambda m: "\n## " + _strip_latex_commands(m.group(1)) + "\n", text)
    text = re.sub(r"\\subsection\*?\{([^}]*)\}", lambda m: "\n### " + _strip_latex_commands(m.group(1)) + "\n", text)
    text = re.sub(r"\\subsubsection\*?\{([^}]*)\}", lambda m: "\n#### " + _strip_latex_commands(m.group(1)) + "\n", text)
    text = re.sub(r"\\begin\{(?:itemize|enumerate)\}", "\n", text)
    text = re.sub(r"\\end\{(?:itemize|enumerate)\}", "\n", text)
    text = re.sub(r"\\item\b", "\n- ", text)
    text = re.sub(r"\\begin\{figure\*?\}(.*?)\\end\{figure\*?\}", lambda m: "\nFigure: " + (_strip_latex_commands(re.search(r"\\caption\{([^}]*)\}", m.group(1), re.S).group(1)) if re.search(r"\\caption\{([^}]*)\}", m.group(1), re.S) else "") + "\n", text, flags=re.S)

    # Strip document preamble before \begin{document} if present
    doc_m = re.search(r"\\begin\{document\}", text)
    if doc_m:
        title_part = "\n".join(ln for ln in text[:doc_m.start()].splitlines() if ln.strip().startswith("# "))
        text = (title_part + "\n" if title_part else "") + text[doc_m.end():]
    text = re.sub(r"\\end\{document\}.*$", "", text, flags=re.S)

    out_lines: List[str] = []
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("#"):
            out_lines.append(s)
        elif s.startswith("- "):
            out_lines.append("- " + _strip_latex_commands(s[2:]))
        elif not s:
            out_lines.append("")
        else:
            cleaned = _strip_latex_commands(s)
            if cleaned:
                out_lines.append(cleaned)
    return out_lines, latex_tables


def split_sentences(text: str) -> List[Tuple[str, int, int]]:
    """Split English/Chinese scientific prose into sentences with character offsets."""
    if not text.strip():
        return []
    # Protect common scientific abbreviations and decimals
    protected = text
    abbrevs = [
        "et al.", "Fig.", "Figs.", "Tab.", "Eq.", "Eqs.", "Sec.", "Ref.", "Refs.",
        "Dr.", "Prof.", "Mr.", "Ms.", "vs.", "e.g.", "i.e.", "cf.", "No.", "Vol.", "p.", "pp."
    ]
    placeholders: List[Tuple[str, str]] = []
    for idx, ab in enumerate(abbrevs):
        ph = f"__ABBR{idx}__"
        if ab in protected:
            protected = protected.replace(ab, ph)
            placeholders.append((ph, ab))

    # Protect decimals like 3.14 or 0.05
    protected = re.sub(r"(\d)\.(\d)", r"\1__DOT__\2", protected)

    # Split on sentence-ending punctuation followed by whitespace/end or Chinese punctuation
    pattern = re.compile(r"(?:[^\.!\?。！？]+(?:[\.!\?]+(?=\s|$)|[。！？])?)", re.S)
    results: List[Tuple[str, int, int]] = []
    cursor = 0
    for m in pattern.finditer(protected):
        seg = m.group(0)
        if not seg.strip():
            continue
        restored = seg.replace("__DOT__", ".")
        for ph, ab in placeholders:
            restored = restored.replace(ph, ab)
        clean = restored.strip()
        if not clean:
            continue
        # Find exact span in original text
        pos = text.find(clean, cursor)
        if pos == -1:
            pos = cursor
        end = pos + len(clean)
        cursor = end
        results.append((clean, pos, end))
    return results


def parse_numeric_value(cell: str) -> Optional[float]:
    m = re.search(r"([\-\+]?\d+(?:,\d{3})*(?:\.\d+)?)", cell)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def classify_row_role(label: str) -> str:
    low = label.lower()
    if re.search(r"\b(?:w/o|without|ablat|control|placebo|sham|random|dummy|null)\b|(?:对照|消融|无|安慰剂)", low):
        return "intentional_control"
    if re.search(r"\b(?:ours?|proposed|this\s+work|method\s*\(ours\))\b|(?:本文|所提)", low):
        return "proposed_method"
    return "baseline_or_entry"


def enrich_table(table_id: str, source_id: str, page: int, section_id: str, section_title: str,
                 canonical_section: str, label: str, caption: str, headers: List[str],
                 rows: List[List[str]], line_start: int, line_end: int) -> Dict[str, Any]:
    numeric_entries: List[Dict[str, Any]] = []
    structured_rows: List[Dict[str, Any]] = []
    for r_idx, row in enumerate(rows):
        row_label = row[0] if row else f"Row {r_idx + 1}"
        row_role = classify_row_role(row_label)
        row_dict: Dict[str, Any] = {"row_index": r_idx, "row_label": row_label, "row_role": row_role, "cells": {}}
        for c_idx, cell in enumerate(row):
            col_name = headers[c_idx] if c_idx < len(headers) else f"col_{c_idx}"
            row_dict["cells"][col_name] = cell
            if c_idx > 0:
                val = parse_numeric_value(cell)
                if val is not None:
                    unit_m = re.search(r"(%|ms|s|sec|min|MB|GB|FLOPs|GFLOPs|x|×)", cell, re.I)
                    numeric_entries.append({
                        "row_label": row_label,
                        "row_role": row_role,
                        "column": col_name,
                        "raw_cell": cell,
                        "value": val,
                        "unit": unit_m.group(1) if unit_m else "",
                    })
        structured_rows.append(row_dict)

    return {
        "table_id": table_id,
        "label": label,
        "caption": caption,
        "headers": headers,
        "rows": structured_rows,
        "numeric_entries": numeric_entries,
        "locator": {
            "source_id": source_id,
            "section_id": section_id,
            "section_title": section_title,
            "canonical_section": canonical_section,
            "page": page,
            "table_id": table_id,
            "line_start": line_start,
            "line_end": line_end,
        },
    }


def classify_sentence(text: str, canonical_section: str, known_refs: set) -> Dict[str, Any]:
    # Attribution priority:
    # 1. intentional_control
    # 2. limitation_caveat (or in limitations section unless strong causal claim)
    # 3. cited_other (when third-party subject & no author-self override)
    # 4. hypothetical_assumption
    # 5. author_claim
    is_author_self = bool(AUTHOR_SELF_RE.search(text))
    is_author_contrast_override = bool(AUTHOR_CONTRAST_OVERRIDE_RE.search(text))
    is_cited_subj = bool(CITED_OTHER_SUBJECT_RE.search(text))
    is_hyp = bool(HYPOTHETICAL_RE.search(text))
    is_ctrl = bool(INTENTIONAL_CONTROL_RE.search(text))
    is_lim = bool(LIMITATION_CAVEAT_RE.search(text))

    if is_ctrl and not (canonical_section in ("abstract", "conclusion") and CAUSAL_STRONG_RE.search(text)):
        attribution = "intentional_control"
    elif is_cited_subj and not is_author_contrast_override:
        attribution = "cited_other"
    elif canonical_section == "related_work" and (CITATION_BRACKET_RE.search(text) or CITATION_AUTHOR_YEAR_RE.search(text)) and not is_author_self:
        attribution = "cited_other"
    elif is_hyp and not (canonical_section in ("results", "conclusion") and re.search(r"\b(?:observed|measured|found|achieved|recorded)\b", text, re.I)):
        attribution = "hypothetical_assumption"
    elif is_lim or (canonical_section == "limitations" and not CAUSAL_STRONG_RE.search(text)):
        attribution = "limitation_caveat"
    else:
        attribution = "author_claim"

    # Epistemic modality
    has_causal_neg = bool(CAUSAL_NEGATION_RE.search(text))
    has_causal_strong = bool(CAUSAL_STRONG_RE.search(text)) and not has_causal_neg
    has_universal = bool(UNIVERSAL_STRONG_RE.search(text))
    has_corr = bool(CORRELATIONAL_HEDGED_RE.search(text))
    has_comp = bool(COMPARATIVE_DIRECTIONAL_RE.search(text))

    if has_causal_strong:
        modality = "causal_strong"
    elif has_universal:
        modality = "universal_strong"
    elif has_corr:
        modality = "correlational_hedged"
    elif has_comp:
        modality = "comparative_directional"
    else:
        modality = "descriptive_factual"

    # Scope qualifiers
    scope_qualifiers: List[Dict[str, str]] = []
    for qtype, qpat in SCOPE_QUALIFIER_PATTERNS:
        m = qpat.search(text)
        if m:
            scope_qualifiers.append({"type": qtype, "match": m.group(0)})

    # Citations
    citations: List[Dict[str, Any]] = []
    for m in CITATION_BRACKET_RE.finditer(text):
        raw_key = m.group(1)
        # Expand ranges like 1-3 or lists 1, 2
        keys: List[str] = []
        for part in re.split(r"\s*,\s*", raw_key):
            rm = re.match(r"^(\d+)\s*[\-–]\s*(\d+)$", part.strip())
            if rm:
                a, b = int(rm.group(1)), int(rm.group(2))
                if 0 < b - a <= 30:
                    keys.extend(str(k) for k in range(a, b + 1))
                else:
                    keys.append(part.strip())
            else:
                keys.append(part.strip())
        for k in keys:
            citations.append({
                "key": k,
                "style": "numeric",
                "resolved_in_references": (k in known_refs) if known_refs else None,
            })
    for m in CITATION_AUTHOR_YEAR_RE.finditer(text):
        for part in m.group(1).split(";"):
            k = part.strip()
            author_last = k.split()[0].rstrip(",").lower()
            resolved = any(author_last in r.lower() for r in known_refs) if known_refs else None
            citations.append({
                "key": k,
                "style": "author_year",
                "resolved_in_references": resolved,
            })

    # Numeric mentions (exclude citation numbers like [1], (Author, 2020) and structural IDs like Table 1 / RQ1)
    text_for_nums = CITATION_BRACKET_RE.sub(" ", text)
    text_for_nums = CITATION_AUTHOR_YEAR_RE.sub(" ", text_for_nums)
    text_for_nums = re.sub(r"\b(?:Table|Tab\.|Figure|Fig\.|Section|Sec\.|Equation|Eq\.|RQ|H)\s*\d+[a-z]?\b", " ", text_for_nums, flags=re.I)
    nums = [m.group(0).strip() for m in NUMERIC_TOKEN_RE.finditer(text_for_nums)]

    # Discourse markers
    markers = [mtype for mtype, mpat in DISCOURSE_MARKERS.items() if mpat.search(text)]

    return {
        "attribution": attribution,
        "epistemic_modality": modality,
        "has_causal_strong": has_causal_strong,
        "has_causal_negation": has_causal_neg,
        "has_universal_strong": has_universal,
        "has_correlational_hedged": has_corr,
        "has_comparative_directional": has_comp,
        "scope_qualifiers": scope_qualifiers,
        "citations": citations,
        "numeric_mentions": nums,
        "discourse_markers": markers,
    }


def parse_references_keys(ref_lines: List[str]) -> set:
    keys = set()
    for ln in ref_lines:
        s = ln.strip()
        if not s:
            continue
        m = re.match(r"^\[(\d+)\]|^(\d+)\.\s+", s)
        if m:
            keys.add(m.group(1) or m.group(2))
        # Also store author-year line snippet for author-year resolution
        yr = re.search(r"\b(19|20)\d{2}[a-z]?\b", s)
        if yr:
            keys.add(s[:120])
    return keys


def is_heading_line(line: str) -> Optional[Tuple[int, str]]:
    s = line.strip()
    if not s or len(s) > 140:
        return None
    # Markdown heading
    m = re.match(r"^(#{1,4})\s+(.+)$", s)
    if m:
        return len(m.group(1)), m.group(2).strip()
    # Numbered academic heading like "1. Introduction", "2.1 Study Design", "3 Results"
    m2 = re.match(r"^(\d+(?:\.\d+){0,2})\.?\s+([A-Z\u4e00-\u9fff][^\.\n]{1,90})$", s)
    if m2:
        title = m2.group(2).strip()
        # Reject lines that look like full sentences or list items with values
        if len(title.split()) <= 12 and not title.endswith((".", "。", ";", ",")) and "=" not in title:
            lvl = m2.group(1).count(".") + 2
            return lvl, f"{m2.group(1)} {title}"
    # Standalone canonical heading ("Abstract", "Introduction", "Methods", "Results", "Discussion", "Conclusion", "Limitations", "References", "摘要", "引言", "方法", "结果", "讨论", "结论")
    if len(s) <= 45 and not s.endswith((".", "。", ";", ",", ":", "：")):
        if canonicalize_section(s) != "other":
            return 2, s
    return None


def parse_document_pages(
    source_id: str,
    pages: List[str],
    is_latex: bool = False,
    pre_extracted_tables: Optional[List[Dict[str, Any]]] = None,
    id_counters: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    if id_counters is None:
        id_counters = {"sec": 0, "para": 0, "sent": 0, "tbl": 0, "fig": 0}

    sections: List[Dict[str, Any]] = []
    paragraphs: List[Dict[str, Any]] = []
    sentences: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []
    figures: List[Dict[str, Any]] = []
    truncation_hits: List[Dict[str, Any]] = []

    def new_section(title: str, page: int, line_no: int) -> Dict[str, Any]:
        id_counters["sec"] += 1
        sec = {
            "section_id": f"SEC{id_counters['sec']:02d}",
            "source_id": source_id,
            "title": title,
            "canonical_section": canonicalize_section(title),
            "page_start": page,
            "line_start": line_no,
            "line_end": line_no,
            "paragraph_ids": [],
            "sentence_ids": [],
        }
        sections.append(sec)
        return sec

    # First pass: collect raw lines across pages with page & line metadata
    all_lines: List[Tuple[int, int, str]] = []
    global_line = 0
    for p_idx, p_text in enumerate(pages):
        pno = p_idx + 1
        if TRUNCATION_CUE_RE.search(p_text):
            truncation_hits.append({"source_id": source_id, "page": pno, "cue": TRUNCATION_CUE_RE.search(p_text).group(0)})
        for ln in p_text.splitlines():
            global_line += 1
            all_lines.append((pno, global_line, ln))

    # Pre-scan references section lines to build known_refs
    ref_lines: List[str] = []
    in_ref = False
    for _, _, ln in all_lines:
        h = is_heading_line(ln)
        if h:
            in_ref = (canonicalize_section(h[1]) == "references")
        elif in_ref:
            ref_lines.append(ln)
    known_refs = parse_references_keys(ref_lines)

    current_sec = new_section("Document Header", 1, 1)
    i = 0
    n_lines = len(all_lines)
    pending_table_caption: Optional[Tuple[str, str, int, int]] = None

    while i < n_lines:
        pno, lno, raw_ln = all_lines[i]
        s = raw_ln.strip()

        if not s:
            i += 1
            continue

        # Check heading
        h = is_heading_line(raw_ln)
        if h:
            # Special case: H1 at very start of document is title
            if h[0] == 1 and len(sections) == 1 and not current_sec["sentence_ids"]:
                current_sec["title"] = h[1]
                current_sec["canonical_section"] = "title"
            else:
                current_sec = new_section(h[1], pno, lno)
            pending_table_caption = None
            i += 1
            continue

        # Check Table caption line
        tbl_cap_m = re.match(r"^(Table\s+\d+[A-Za-z]?|Tab\.\s*\d+|表\s*\d+)\s*[:\.：\-]?\s*(.*)$", s, re.I)
        if tbl_cap_m:
            pending_table_caption = (tbl_cap_m.group(1), tbl_cap_m.group(2).strip() or s, pno, lno)
            i += 1
            continue

        # Check Figure caption line
        fig_cap_m = re.match(r"^(Figure\s+\d+[A-Za-z]?|Fig\.\s*\d+|图\s*\d+)\s*[:\.：\-]?\s*(.*)$", s, re.I)
        if fig_cap_m:
            id_counters["fig"] += 1
            fid = f"FIG{id_counters['fig']:02d}"
            figures.append({
                "figure_id": fid,
                "label": fig_cap_m.group(1),
                "caption": fig_cap_m.group(2).strip() or s,
                "locator": {
                    "source_id": source_id,
                    "section_id": current_sec["section_id"],
                    "section_title": current_sec["title"],
                    "canonical_section": current_sec["canonical_section"],
                    "page": pno,
                    "figure_id": fid,
                    "line_start": lno,
                    "line_end": lno,
                },
            })
            i += 1
            continue

        # Check Markdown pipe table
        if s.startswith("|") and s.endswith("|") and s.count("|") >= 2:
            tbl_start_p, tbl_start_l = pno, lno
            tbl_lines: List[str] = []
            while i < n_lines:
                _, cur_l, cur_raw = all_lines[i]
                cs = cur_raw.strip()
                if cs.startswith("|") and cs.count("|") >= 2:
                    tbl_lines.append(cs)
                    tbl_end_l = cur_l
                    i += 1
                else:
                    break
            parsed_rows: List[List[str]] = []
            for tl in tbl_lines:
                cells = [c.strip() for c in tl.strip("|").split("|")]
                # Skip separator row | --- | --- |
                if all(re.match(r"^:?-{2,}:?$", c) or c == "" for c in cells):
                    continue
                parsed_rows.append(cells)
            if parsed_rows:
                id_counters["tbl"] += 1
                tid = f"TBL{id_counters['tbl']:02d}"
                headers = parsed_rows[0]
                body_rows = parsed_rows[1:]
                lbl = pending_table_caption[0] if pending_table_caption else f"Table {id_counters['tbl']}"
                cap = pending_table_caption[1] if pending_table_caption else f"Table {id_counters['tbl']}"
                tables.append(enrich_table(
                    tid, source_id, tbl_start_p, current_sec["section_id"], current_sec["title"],
                    current_sec["canonical_section"], lbl, cap, headers, body_rows, tbl_start_l, tbl_end_l
                ))
            pending_table_caption = None
            continue

        # Check whitespace/tab-aligned table immediately after a Table caption (common in PDF/TXT)
        if pending_table_caption and (re.search(r"\t|\s{2,}", raw_ln) and len(re.split(r"\t+|\s{2,}", s)) >= 2):
            tbl_start_p, tbl_start_l = pno, lno
            aligned_rows: List[List[str]] = []
            tbl_end_l = lno
            while i < n_lines:
                _, cur_l, cur_raw = all_lines[i]
                cs = cur_raw.strip()
                if not cs:
                    break
                cols = [c.strip() for c in re.split(r"\t+|\s{2,}", cs) if c.strip()]
                if len(cols) >= 2:
                    aligned_rows.append(cols)
                    tbl_end_l = cur_l
                    i += 1
                else:
                    break
            if len(aligned_rows) >= 2:
                id_counters["tbl"] += 1
                tid = f"TBL{id_counters['tbl']:02d}"
                tables.append(enrich_table(
                    tid, source_id, tbl_start_p, current_sec["section_id"], current_sec["title"],
                    current_sec["canonical_section"], pending_table_caption[0], pending_table_caption[1],
                    aligned_rows[0], aligned_rows[1:], tbl_start_l, tbl_end_l
                ))
                pending_table_caption = None
                continue
            pending_table_caption = None

        # Accumulate paragraph until blank line, heading, or table/caption
        para_start_p, para_start_l = pno, lno
        para_lines: List[str] = []
        para_end_l = lno
        while i < n_lines:
            cp, cl, cr = all_lines[i]
            cs = cr.strip()
            if not cs:
                break
            if para_lines and (is_heading_line(cr) or (cs.startswith("|") and cs.count("|") >= 2) or re.match(r"^(?:Table|Tab\.|Figure|Fig\.|表|图)\s*\d+", cs, re.I)):
                break
            # Keep bullet items as separate paragraphs so contribution lists split cleanly
            if para_lines and re.match(r"^(?:[-*•]|\(\d+\)|\d+\))\s+", cs):
                break
            para_lines.append(cs)
            para_end_l = cl
            i += 1

        para_text = " ".join(para_lines).strip()
        if not para_text:
            continue

        id_counters["para"] += 1
        pid = f"P{id_counters['para']:04d}"
        para_sent_ids: List[str] = []

        if current_sec["canonical_section"] != "references":
            for s_text, c_start, c_end in split_sentences(para_text):
                id_counters["sent"] += 1
                sid = f"S{id_counters['sent']:04d}"
                tags = classify_sentence(s_text, current_sec["canonical_section"], known_refs)
                locator = {
                    "source_id": source_id,
                    "section_id": current_sec["section_id"],
                    "section_title": current_sec["title"],
                    "canonical_section": current_sec["canonical_section"],
                    "page": para_start_p,
                    "paragraph_id": pid,
                    "sentence_id": sid,
                    "line_start": para_start_l,
                    "line_end": para_end_l,
                    "char_start": c_start,
                    "char_end": c_end,
                }
                sentences.append({
                    "sentence_id": sid,
                    "text": s_text,
                    "locator": locator,
                    **tags,
                })
                para_sent_ids.append(sid)
                current_sec["sentence_ids"].append(sid)

        paragraphs.append({
            "paragraph_id": pid,
            "section_id": current_sec["section_id"],
            "canonical_section": current_sec["canonical_section"],
            "page": para_start_p,
            "line_start": para_start_l,
            "line_end": para_end_l,
            "text": para_text,
            "sentence_ids": para_sent_ids,
        })
        current_sec["paragraph_ids"].append(pid)
        current_sec["line_end"] = para_end_l

    # Append pre-extracted LaTeX tables
    if pre_extracted_tables:
        for lt in pre_extracted_tables:
            id_counters["tbl"] += 1
            tid = f"TBL{id_counters['tbl']:02d}"
            # Map line_start to nearest section
            sec_match = sections[-1] if sections else {"section_id": "SEC01", "title": "Body", "canonical_section": "results"}
            for sc in sections:
                if sc["line_start"] <= lt["line_start"]:
                    sec_match = sc
            tables.append(enrich_table(
                tid, source_id, 1, sec_match["section_id"], sec_match["title"],
                sec_match["canonical_section"], lt["label"], lt["caption"],
                lt["headers"], lt["rows"], lt["line_start"], lt["line_end"]
            ))

    return {
        "sections": sections,
        "paragraphs": paragraphs,
        "sentences": sentences,
        "tables": tables,
        "figures": figures,
        "known_references_count": len(known_refs),
        "truncation_hits": truncation_hits,
    }


def extract_argument_spine(
    sentences: List[Dict[str, Any]],
    tables: List[Dict[str, Any]],
    figures: List[Dict[str, Any]],
) -> Dict[str, List[Dict[str, Any]]]:
    """Build the 9 structural argument-spine node lists with exact sentence/table locators."""
    research_questions: List[Dict[str, Any]] = []
    hypotheses: List[Dict[str, Any]] = []
    method_assumptions: List[Dict[str, Any]] = []
    evidence_items: List[Dict[str, Any]] = []
    findings: List[Dict[str, Any]] = []
    conclusions: List[Dict[str, Any]] = []
    contributions: List[Dict[str, Any]] = []
    limitations: List[Dict[str, Any]] = []
    discourse_markers: List[Dict[str, Any]] = []

    rq_n = hyp_n = ma_n = ev_n = fn_n = co_n = ct_n = lm_n = dm_n = 0

    for s in sentences:
        txt = s["text"]
        loc = s["locator"]
        sec = loc["canonical_section"]
        attr = s["attribution"]

        # 1. Research questions (primarily abstract/introduction/methods)
        if sec in ("abstract", "introduction", "methods", "other") and attr == "author_claim":
            if RESEARCH_QUESTION_RE.search(txt) or (txt.rstrip().endswith(("?", "？")) and sec in ("introduction", "abstract")):
                rq_n += 1
                rq_label_m = re.search(r"\b(RQ\s*\d+|Q\s*\d+)\b|(研究问题\s*\d+)", txt, re.I)
                research_questions.append({
                    "node_id": f"RQ{rq_n:02d}",
                    "explicit_label": (rq_label_m.group(0).replace(" ", "") if rq_label_m else f"RQ{rq_n}"),
                    "text": txt,
                    "locator": loc,
                    "attribution": attr,
                })

        # 2. Hypotheses
        if HYPOTHESIS_RE.search(txt) and attr in ("author_claim", "hypothetical_assumption"):
            hyp_n += 1
            h_lbl = re.search(r"\b(H\s*\d+)\b", txt)
            hypotheses.append({
                "node_id": f"HYP{hyp_n:02d}",
                "explicit_label": h_lbl.group(1).replace(" ", "") if h_lbl else f"H{hyp_n}",
                "text": txt,
                "locator": loc,
                "attribution": attr,
            })

        # 3. Method assumptions & design scope
        if sec in ("methods", "experiments", "introduction", "other") and (
            METHOD_ASSUMPTION_RE.search(txt)
            or s["scope_qualifiers"]
            or attr == "hypothetical_assumption"
        ):
            ma_n += 1
            method_assumptions.append({
                "node_id": f"MA{ma_n:02d}",
                "text": txt,
                "locator": loc,
                "attribution": attr,
                "scope_qualifiers": s["scope_qualifiers"],
                "epistemic_modality": s["epistemic_modality"],
            })

        # 4. Contributions (abstract/introduction)
        if sec in ("abstract", "introduction") and attr == "author_claim" and CONTRIBUTION_RE.search(txt):
            ct_n += 1
            contributions.append({
                "node_id": f"CTB{ct_n:02d}",
                "text": txt,
                "locator": loc,
                "attribution": attr,
                "epistemic_modality": s["epistemic_modality"],
            })

        # 5. Evidence items (results/experiments/methods quantitative or observational reports, or table/figure refs)
        has_table_fig_ref = bool(re.search(r"\b(?:Table|Tab\.|Figure|Fig\.)\s*\d+\b|(?:表|图)\s*\d+", txt, re.I))
        if sec in ("results", "experiments", "methods", "discussion") and (
            s["numeric_mentions"] or has_table_fig_ref or s["has_correlational_hedged"] or s["has_comparative_directional"]
        ):
            ev_n += 1
            evidence_items.append({
                "node_id": f"EV{ev_n:03d}",
                "evidence_kind": "empirical_result" if sec in ("results", "experiments") else ("method_observation" if sec == "methods" else "discussed_evidence"),
                "text": txt,
                "locator": loc,
                "attribution": attr,
                "epistemic_modality": s["epistemic_modality"],
                "numeric_mentions": s["numeric_mentions"],
                "scope_qualifiers": s["scope_qualifiers"],
                "citations": s["citations"],
            })

        # 6. Findings (author claims in results/experiments)
        if sec in ("results", "experiments") and attr == "author_claim":
            fn_n += 1
            findings.append({
                "node_id": f"FND{fn_n:03d}",
                "text": txt,
                "locator": loc,
                "attribution": attr,
                "epistemic_modality": s["epistemic_modality"],
                "numeric_mentions": s["numeric_mentions"],
                "scope_qualifiers": s["scope_qualifiers"],
                "has_causal_strong": s["has_causal_strong"],
                "has_universal_strong": s["has_universal_strong"],
                "has_correlational_hedged": s["has_correlational_hedged"],
            })

        # 7. Conclusions (author claims in abstract, discussion, conclusion)
        if sec in ("abstract", "discussion", "conclusion") and attr == "author_claim":
            co_n += 1
            conclusions.append({
                "node_id": f"CLM{co_n:03d}",
                "text": txt,
                "locator": loc,
                "attribution": attr,
                "epistemic_modality": s["epistemic_modality"],
                "numeric_mentions": s["numeric_mentions"],
                "scope_qualifiers": s["scope_qualifiers"],
                "citations": s["citations"],
                "has_causal_strong": s["has_causal_strong"],
                "has_causal_negation": s["has_causal_negation"],
                "has_universal_strong": s["has_universal_strong"],
                "has_correlational_hedged": s["has_correlational_hedged"],
                "has_comparative_directional": s["has_comparative_directional"],
            })

        # 8. Limitations
        if attr == "limitation_caveat" or sec == "limitations":
            lm_n += 1
            limitations.append({
                "node_id": f"LIM{lm_n:02d}",
                "text": txt,
                "locator": loc,
                "attribution": attr,
                "scope_qualifiers": s["scope_qualifiers"],
            })

        # 9. Discourse markers
        if s["discourse_markers"]:
            dm_n += 1
            discourse_markers.append({
                "node_id": f"DM{dm_n:03d}",
                "markers": s["discourse_markers"],
                "text": txt,
                "locator": loc,
                "attribution": attr,
                "epistemic_modality": s["epistemic_modality"],
            })

    # Also register tables and figures as structured evidence items
    for tbl in tables:
        ev_n += 1
        evidence_items.append({
            "node_id": f"EV{ev_n:03d}",
            "evidence_kind": "table",
            "table_id": tbl["table_id"],
            "label": tbl["label"],
            "text": f"{tbl['label']}: {tbl['caption']}",
            "locator": tbl["locator"],
            "attribution": "author_claim",
            "numeric_entries_count": len(tbl["numeric_entries"]),
        })
    for fig in figures:
        ev_n += 1
        evidence_items.append({
            "node_id": f"EV{ev_n:03d}",
            "evidence_kind": "figure",
            "figure_id": fig["figure_id"],
            "label": fig["label"],
            "text": f"{fig['label']}: {fig['caption']}",
            "locator": fig["locator"],
            "attribution": "author_claim",
        })

    return {
        "research_questions": research_questions,
        "hypotheses": hypotheses,
        "method_assumptions": method_assumptions,
        "evidence_items": evidence_items,
        "findings": findings,
        "conclusions": conclusions,
        "contributions": contributions,
        "limitations": limitations,
        "discourse_markers": discourse_markers,
    }


def extract_output_contract_fields(output_contract: Any) -> List[str]:
    fields: List[str] = []
    if isinstance(output_contract, list):
        for item in output_contract:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict) and "name" in item:
                fields.append(str(item["name"]))
    elif isinstance(output_contract, dict):
        if "required" in output_contract and isinstance(output_contract["required"], list):
            for k in output_contract["required"]:
                if isinstance(k, str) and k not in fields:
                    fields.append(k)
        if "properties" in output_contract and isinstance(output_contract["properties"], dict):
            for k in output_contract["properties"].keys():
                if k not in fields:
                    fields.append(k)
        if not fields:
            # Flat mapping of field_name -> description/type/schema
            for k in output_contract.keys():
                if k not in ("type", "description", "title", "$schema", "additionalProperties"):
                    fields.append(k)
    return fields


def extract_task_checklist(task_md_text: str, case_data: Dict[str, Any]) -> List[str]:
    items: List[str] = []
    for k in ("check_items", "review_facets", "checklist", "requirements", "questions", "facets"):
        val = case_data.get(k)
        if isinstance(val, list):
            for it in val:
                items.append(it if isinstance(it, str) else json.dumps(it, ensure_ascii=False))
    for ln in task_md_text.splitlines():
        m = re.match(r"^\s*(?:[-*]|\d+\.)\s+(.{8,240})$", ln)
        if m:
            txt = m.group(1).strip()
            if txt not in items:
                items.append(txt)
    return items[:40]


def discover_source_files(input_dir: str, case_data: Dict[str, Any]) -> List[str]:
    found: List[str] = []
    seen_abs = set()

    # First check explicit file pointers in case.json if any
    for key in ("files", "materials", "inputs", "documents", "artifacts", "source_files", "manuscript", "paper_path"):
        val = case_data.get(key)
        candidates: List[str] = []
        if isinstance(val, str):
            candidates.append(val)
        elif isinstance(val, list):
            for it in val:
                if isinstance(it, str):
                    candidates.append(it)
                elif isinstance(it, dict):
                    for pk in ("path", "file", "filename", "relpath", "uri"):
                        if isinstance(it.get(pk), str):
                            candidates.append(it[pk])
        for c in candidates:
            p = c if os.path.isabs(c) else os.path.join(input_dir, c)
            if os.path.isfile(p):
                ap = os.path.abspath(p)
                if ap not in seen_abs and os.path.basename(ap).lower() not in SKIP_FILENAMES:
                    seen_abs.add(ap)
                    found.append(ap)

    # Walk input_dir to discover all real source files (never rely solely on case.json labels)
    if os.path.isdir(input_dir):
        for root, _, filenames in os.walk(input_dir):
            for fn in sorted(filenames):
                if fn.lower() in SKIP_FILENAMES:
                    continue
                fp = os.path.abspath(os.path.join(root, fn))
                if fp in seen_abs:
                    continue
                ext = os.path.splitext(fn)[1].lower()
                if ext in SOURCE_EXTENSIONS:
                    seen_abs.add(fp)
                    found.append(fp)

    return found


def main() -> int:
    ap = argparse.ArgumentParser(description="Extract argument graph and case brief from scientific manuscript inputs.")
    ap.add_argument("--input-dir", required=True, help="Directory containing case.json, task.md, and source files (e.g. /input)")
    ap.add_argument("--work-dir", required=True, help="Scratch working directory for outputs (e.g. /app/work)")
    ap.add_argument("--case-json", default=None, help="Optional explicit path to case.json")
    ap.add_argument("--task-md", default=None, help="Optional explicit path to task.md")
    ap.add_argument("--max-ocr-pages", type=int, default=20, help="Max scanned/empty PDF pages to OCR per file")
    ap.add_argument("--ocr-lang", default="eng+chi_sim", help="Tesseract OCR language pack")
    args = ap.parse_args()

    os.makedirs(args.work_dir, exist_ok=True)
    case_json_path = args.case_json or os.path.join(args.input_dir, "case.json")
    task_md_path = args.task_md or os.path.join(args.input_dir, "task.md")

    case_data: Dict[str, Any] = {}
    case_warnings: List[str] = []
    if os.path.isfile(case_json_path):
        try:
            with open(case_json_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                case_data = loaded
            else:
                case_warnings.append("case.json top-level value is not a JSON object")
        except Exception as e:
            case_warnings.append(f"Failed to parse case.json: {e}")
    else:
        case_warnings.append(f"case.json not found at {case_json_path}")

    task_md_text = ""
    if os.path.isfile(task_md_path):
        try:
            task_md_text = open(task_md_path, "r", encoding="utf-8", errors="replace").read()
        except Exception as e:
            case_warnings.append(f"Failed to read task.md: {e}")
    else:
        case_warnings.append(f"task.md not found at {task_md_path}")

    case_id = str(case_data.get("case_id", "")).strip()
    if not case_id:
        case_id = "[NOT_REPORTED]"
        case_warnings.append("case_id missing in case.json")

    output_contract = case_data.get("output_contract", {})
    required_contract_fields = extract_output_contract_fields(output_contract)
    source_files = discover_source_files(args.input_dir, case_data)

    id_counters = {"sec": 0, "para": 0, "sent": 0, "tbl": 0, "fig": 0}
    all_sections: List[Dict[str, Any]] = []
    all_paragraphs: List[Dict[str, Any]] = []
    all_sentences: List[Dict[str, Any]] = []
    all_tables: List[Dict[str, Any]] = []
    all_figures: List[Dict[str, Any]] = []
    all_truncation_hits: List[Dict[str, Any]] = []
    file_manifest: List[Dict[str, Any]] = []
    ingest_errors: List[Dict[str, Any]] = []

    total_pages = 0
    extracted_pages = 0
    ocr_pages_all: List[Dict[str, Any]] = []
    empty_pages_all: List[Dict[str, Any]] = []
    garbled_pages_all: List[Dict[str, Any]] = []
    known_refs_total = 0

    for fp in source_files:
        rel_id = os.path.relpath(fp, args.input_dir).replace("\\", "/")
        ext = os.path.splitext(fp)[1].lower()
        size_bytes = os.path.getsize(fp)
        digest = sha256_file(fp)
        pre_tables: List[Dict[str, Any]] = []

        if size_bytes == 0:
            err_rec = {"source_id": rel_id, "error": "empty_file (0 bytes)"}
            ingest_errors.append(err_rec)
            file_manifest.append({"source_id": rel_id, "ext": ext, "bytes": size_bytes, "sha256": digest, "status": "failed", "error": err_rec["error"]})
            continue

        if ext == ".pdf":
            res = extract_pdf(fp, max_ocr_pages=args.max_ocr_pages, ocr_lang=args.ocr_lang)
        elif ext in (".tex", ".latex"):
            try:
                raw = open(fp, "r", encoding="utf-8", errors="replace").read()
                lines_clean, pre_tables = preprocess_latex_to_structured_lines(raw)
                res = {"ok": True, "backend": "stdlib_latex", "pages": ["\n".join(lines_clean)], "error": None}
            except Exception as e:
                res = {"ok": False, "backend": "failed", "pages": [], "error": f"latex parse error: {e}"}
        elif ext in (".md", ".markdown", ".txt", ".text"):
            try:
                raw = open(fp, "r", encoding="utf-8", errors="replace").read()
                g = detect_garble(raw)
                res = {"ok": True, "backend": "stdlib_text", "pages": [raw], "error": None, "garbled_pages": [{"page": 1, **g}] if g["is_garbled"] else []}
            except Exception as e:
                res = {"ok": False, "backend": "failed", "pages": [], "error": f"text read error: {e}"}
        elif ext == ".docx":
            res = extract_docx(fp)
        elif ext in (".xml", ".jats", ".nxml"):
            res = extract_xml_jats(fp)
        elif ext in (".html", ".htm"):
            res = extract_html(fp)
        elif ext in (".csv", ".tsv"):
            res = extract_csv_tsv(fp)
        elif ext == ".json":
            res = extract_json_document(fp)
        else:
            res = {"ok": False, "backend": "unsupported", "pages": [], "error": f"unsupported extension: {ext}"}

        if not res.get("ok"):
            err_rec = {"source_id": rel_id, "error": res.get("error", "unknown extraction error")}
            ingest_errors.append(err_rec)
            file_manifest.append({"source_id": rel_id, "ext": ext, "bytes": size_bytes, "sha256": digest, "status": "failed", "backend": res.get("backend"), "error": err_rec["error"]})
            continue

        pages = res.get("pages", [])
        n_pg = len(pages)
        total_pages += n_pg
        empty_p = res.get("empty_pages", [])
        ocr_p = res.get("ocr_pages", [])
        garbled_p = res.get("garbled_pages", [])
        extracted_pages += (n_pg - len(empty_p))
        for pno in ocr_p:
            ocr_pages_all.append({"source_id": rel_id, "page": pno})
        for pno in empty_p:
            empty_pages_all.append({"source_id": rel_id, "page": pno})
        for gp in garbled_p:
            garbled_pages_all.append({"source_id": rel_id, **gp})

        parsed = parse_document_pages(
            source_id=rel_id,
            pages=pages,
            is_latex=(ext in (".tex", ".latex")),
            pre_extracted_tables=pre_tables,
            id_counters=id_counters,
        )
        all_sections.extend(parsed["sections"])
        all_paragraphs.extend(parsed["paragraphs"])
        all_sentences.extend(parsed["sentences"])
        all_tables.extend(parsed["tables"])
        all_figures.extend(parsed["figures"])
        all_truncation_hits.extend(parsed["truncation_hits"])
        known_refs_total += parsed["known_references_count"]

        file_manifest.append({
            "source_id": rel_id,
            "ext": ext,
            "bytes": size_bytes,
            "sha256": digest,
            "status": "parsed_with_warnings" if (empty_p or garbled_p) else "parsed",
            "backend": res.get("backend"),
            "pages": n_pg,
            "empty_pages": empty_p,
            "ocr_pages": ocr_p,
            "garbled_pages": [g["page"] for g in garbled_p],
            "sentences_extracted": len(parsed["sentences"]),
            "tables_extracted": len(parsed["tables"]),
        })

    # Fallback: if no standalone source files were parsed, inspect embedded text fields in case.json
    if not all_sentences and isinstance(case_data, dict):
        for emb_key in ("manuscript", "paper_text", "document", "text", "content", "excerpt", "paper"):
            val = case_data.get(emb_key)
            if isinstance(val, str) and len(val.strip()) > 40:
                src_id = f"case.json#{emb_key}"
                parsed = parse_document_pages(src_id, [val], id_counters=id_counters)
                all_sections.extend(parsed["sections"])
                all_paragraphs.extend(parsed["paragraphs"])
                all_sentences.extend(parsed["sentences"])
                all_tables.extend(parsed["tables"])
                all_figures.extend(parsed["figures"])
                all_truncation_hits.extend(parsed["truncation_hits"])
                total_pages += 1
                extracted_pages += 1
                file_manifest.append({
                    "source_id": src_id,
                    "ext": ".json_embedded",
                    "bytes": len(val.encode("utf-8")),
                    "sha256": hashlib.sha256(val.encode("utf-8")).hexdigest(),
                    "status": "parsed",
                    "backend": "case_json_embedded",
                    "pages": 1,
                    "sentences_extracted": len(parsed["sentences"]),
                    "tables_extracted": len(parsed["tables"]),
                })

    spine = extract_argument_spine(all_sentences, all_tables, all_figures)

    detected_canonical = sorted({sc["canonical_section"] for sc in all_sections if sc["canonical_section"] != "other"})
    expected_core = ["abstract", "introduction", "methods", "results", "conclusion"]
    missing_core = [c for c in expected_core if c not in detected_canonical and not (c == "conclusion" and "discussion" in detected_canonical)]
    truncation_detected = bool(all_truncation_hits)
    is_complete_text = (
        len(all_sentences) > 0
        and len(ingest_errors) == 0
        and len(empty_pages_all) == 0
        and len(garbled_pages_all) == 0
        and not truncation_detected
    )

    coverage = {
        "total_files_discovered": len(source_files),
        "files_parsed": sum(1 for f in file_manifest if f["status"].startswith("parsed")),
        "files_failed": len(ingest_errors),
        "total_pages": total_pages,
        "extracted_pages": extracted_pages,
        "ocr_pages": ocr_pages_all,
        "empty_or_scanned_pages": empty_pages_all,
        "garbled_pages": garbled_pages_all,
        "truncation_detected": truncation_detected,
        "truncation_hits": all_truncation_hits,
        "detected_canonical_sections": detected_canonical,
        "missing_core_sections": missing_core,
        "total_sections": len(all_sections),
        "total_paragraphs": len(all_paragraphs),
        "total_sentences": len(all_sentences),
        "total_tables": len(all_tables),
        "total_figures": len(all_figures),
        "known_references_count": known_refs_total,
        "is_complete_text": is_complete_text,
    }

    attribution_counts: Dict[str, int] = {}
    for s in all_sentences:
        a = s["attribution"]
        attribution_counts[a] = attribution_counts.get(a, 0) + 1

    case_brief = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "case_json_path": case_json_path if os.path.isfile(case_json_path) else None,
        "task_md_path": task_md_path if os.path.isfile(task_md_path) else None,
        "output_contract": output_contract,
        "required_contract_fields": required_contract_fields,
        "task_checklist": extract_task_checklist(task_md_text, case_data),
        "case_metadata": {k: v for k, v in case_data.items() if k not in ("manuscript", "paper_text", "text", "content", "document")},
        "file_manifest": file_manifest,
        "ingest_errors": ingest_errors,
        "warnings": case_warnings,
    }

    argument_index = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "coverage": coverage,
        "attribution_summary": attribution_counts,
        "ingest_errors": ingest_errors,
        "sources": file_manifest,
        "sections": all_sections,
        "tables": all_tables,
        "figures": all_figures,
        "sentences": all_sentences,
        "argument_spine": spine,
    }

    brief_path = os.path.join(args.work_dir, "case_brief.json")
    index_path = os.path.join(args.work_dir, "argument_index.json")
    with open(brief_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(case_brief, f, ensure_ascii=False, indent=2)
    with open(index_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(argument_index, f, ensure_ascii=False, indent=2)

    print(
        f"[argument_graph_extract] case_id={case_id} | files={coverage['files_parsed']}/{coverage['total_files_discovered']} "
        f"| sentences={coverage['total_sentences']} | tables={coverage['total_tables']} "
        f"| RQs={len(spine['research_questions'])} | contributions={len(spine['contributions'])} "
        f"| findings={len(spine['findings'])} | conclusions={len(spine['conclusions'])} "
        f"| complete={coverage['is_complete_text']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
