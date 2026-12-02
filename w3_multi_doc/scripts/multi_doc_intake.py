#!/usr/bin/env python3
"""Stage 1: Deterministic multi-document intake, structural indexing, deduplication, and signal extraction.

Reads /input/case.json, /input/task.md, /input/comparison-workorder.json (if present),
/input/corpus-manifest.json (if present), and all supplied source documents under /input/.
Assigns strict per-document source_document_id, locator_scheme (pdf_page ONLY for true PDFs),
and paragraph_id, deduplicates multi-format/multi-version copies of the same paper,
extracts domain-general scientific signals with verbatim quotes, and writes:
  - <work_dir>/case_brief.json
  - <work_dir>/corpus_index.json

Zero required third-party dependencies (Python 3.8+ stdlib baseline).
Optional PDF/OCR accelerators used gracefully when installed:
  pymupdf (fitz) -> pdfplumber -> pypdf / PyPDF2 -> pdftotext -> pdftoppm + tesseract.
"""

import argparse
import csv
import hashlib
import html.parser
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict


CONTROL_FILENAMES = {
    "case.json",
    "task.md",
    "comparison-workorder.json",
    "comparison_workorder.json",
    "workorder.json",
    "corpus-manifest.json",
    "corpus_manifest.json",
    "manifest.json",
    "resources.yaml",
    "resources.yml",
}

SUPPORTED_EXTS = {
    ".pdf",
    ".json",
    ".xml",
    ".jats",
    ".md",
    ".markdown",
    ".txt",
    ".tex",
    ".docx",
    ".csv",
    ".tsv",
    ".html",
    ".htm",
}

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "were", "was", "are",
    "have", "has", "had", "not", "but", "our", "their", "they", "been", "into",
    "than", "then", "also", "such", "can", "may", "will", "more", "most", "only",
    "over", "under", "between", "using", "used", "use", "based", "study", "paper",
    "results", "show", "shown", "shows", "method", "methods", "approach", "data",
    "analysis", "table", "figure", "section", "all", "each", "both", "these",
    "those", "when", "where", "which", "while", "within", "across", "after",
    "before", "during", "through", "about", "other", "however", "therefore",
    "thus", "furthermore", "moreover", "although", "because", "since", "compared",
}

# Known pollutants / dyes / chemical analytes:
# canonical_name -> (case_insensitive_full_name_regex, case_sensitive_abbrev_regex_or_None)
KNOWN_POLLUTANTS = {
    "methylene blue": (r"\bmethylene\s+blue\b", r"(?<![A-Za-z/])\bMB\b(?![A-Za-z/])"),
    "rhodamine B": (r"\brhodamine\s*B\b", r"(?<![A-Za-z/])\bRhB\b(?![A-Za-z/])"),
    "methyl orange": (r"\bmethyl\s+orange\b", r"(?<![A-Za-z/])\bMO\b(?![A-Za-z/])"),
    "congo red": (r"\bcongo\s+red\b", r"(?<![A-Za-z/])\bCR\b(?![A-Za-z/])"),
    "malachite green": (r"\bmalachite\s+green\b", r"(?<![A-Za-z/])\bMG\b(?![A-Za-z/])"),
    "crystal violet": (r"\bcrystal\s+violet\b", r"(?<![A-Za-z/])\bCV\b(?![A-Za-z/])"),
    "acid orange 7": (r"\bacid\s+orange\s*7\b", r"(?<![A-Za-z/])\bAO7\b(?![A-Za-z/])"),
    "reactive black 5": (r"\breactive\s+black\s*5\b", r"(?<![A-Za-z/])\bRB5\b(?![A-Za-z/])"),
    "tetracycline": (r"\btetracycline(?:\s+hydrochloride)?\b", r"(?<![A-Za-z/])\b(?:TC|TCH)\b(?![A-Za-z/])"),
    "ciprofloxacin": (r"\bciprofloxacin\b", r"(?<![A-Za-z/])\bCIP\b(?![A-Za-z/])"),
    "sulfamethoxazole": (r"\bsulfamethoxazole\b", r"(?<![A-Za-z/])\bSMX\b(?![A-Za-z/])"),
    "bisphenol A": (r"\bbisphenol\s*A\b", r"(?<![A-Za-z/])\bBPA\b(?![A-Za-z/])"),
    "phenol": (r"\bphenol\b", None),
    "4-nitrophenol": (r"\b(?:4-nitrophenol|p-nitrophenol)\b", r"(?<![A-Za-z/])\b4-NP\b(?![A-Za-z/])"),
    "2,4-dichlorophenol": (r"\b2,4-dichlorophenol\b", r"(?<![A-Za-z/])\b2,4-DCP\b(?![A-Za-z/])"),
    "Cr(VI)": (r"\bhexavalent\s+chromium\b", r"\b(?:Cr\s*\(\s*VI\s*\)|Cr6\+)"),
    "Pb(II)": (None, r"\b(?:Pb\s*\(\s*II\s*\)|Pb2\+)"),
    "Cd(II)": (None, r"\b(?:Cd\s*\(\s*II\s*\)|Cd2\+)"),
    "As(III)": (r"\barsenite\b", r"\bAs\s*\(\s*III\s*\)"),
    "As(V)": (r"\barsenate\b", r"\bAs\s*\(\s*V\s*\)"),
    "PFOS": (r"\bperfluorooctane\s+sulfonate\b", r"(?<![A-Za-z/])\bPFOS\b(?![A-Za-z/])"),
    "PFOA": (r"\bperfluorooctanoic\s+acid\b", r"(?<![A-Za-z/])\bPFOA\b(?![A-Za-z/])"),
    "nitrate": (r"\bnitrate\b", r"\bNO3-"),
    "ammonia": (r"\bammonia\b", r"\b(?:NH3|NH4\+)"),
    "CO2": (r"\bcarbon\s+dioxide\b", r"\b(?:CO2|CO_2)\b"),
    "NOx": (None, r"\b(?:NOx|NO_x)\b"),
}

# Ambiguous short pollutant abbreviations that require chemical/dye/degradation context
SHORT_ABBREV_POLLUTANTS = {"MB", "MO", "CR", "MG", "CV", "TC", "TCH", "CIP", "SMX", "BPA"}
CHEM_CONTEXT_RE = re.compile(
    r"\b(?:dye|pollutant|contaminant|wastewater|degrad|photocatal|adsorp|removal|"
    r"mg/L|mg\s*L-1|mg/g|catalyst|irradiation|aqueous|solution|effluent|mineralization)\b",
    re.I,
)

# Known materials / catalysts / backbones
KNOWN_MATERIALS = [
    r"\bg-C3N4\b",
    r"\bTiO2\b",
    r"\bBiVO4\b",
    r"\bZnO\b",
    r"\bWO3\b",
    r"\bFe3O4\b",
    r"\bFe2O3\b",
    r"\bCdS\b",
    r"\bMoS2\b",
    r"\bCuO\b",
    r"\bCeO2\b",
    r"\bSnO2\b",
    r"\bBi2WO6\b",
    r"\bBiOBr\b",
    r"\bBiOI\b",
    r"\bBiOCl\b",
    r"\bAg3PO4\b",
    r"\bUiO-66(?:-[A-Za-z0-9]+)?\b",
    r"\bZIF-8\b",
    r"\bMIL-101(?:\([A-Za-z]+\))?\b",
    r"\bMOF-5\b",
    r"\bbiochar\b",
    r"\bhydrochar\b",
    r"\bactivated\s+carbon\b",
    r"\bgraphene\s+oxide\b",
    r"\breduced\s+graphene\s+oxide\b",
    r"\brGO\b",
    r"\bzeolite\b",
    r"\bperovskite\b",
    r"\bMXene\b",
    r"\bTi3C2Tx\b",
    r"\bPt/C\b",
    r"\b(?:Ag|Au|Cu|Fe|N|S|B|P)-doped\s+[A-Za-z0-9()/-]+\b",
    r"\b[A-Z][a-z]?(?:\d)?O\d?/[A-Za-z0-9()-]+\b",
]

# Well-known ML/NLP/CV/biomedical benchmarks
KNOWN_DATASETS = [
    r"\bImageNet(?:-1K|-21K|-A|-R|-C)?\b",
    r"\bCIFAR-(?:10|100)\b",
    r"\bMNIST\b",
    r"\bMS\s*COCO\b",
    r"\bCOCO\b",
    r"\bSQuAD(?:\s*v?[12](?:\.0|\.1)?)?\b",
    r"\bGLUE\b",
    r"\bSuperGLUE\b",
    r"\bMMLU(?:-Pro)?\b",
    r"\bGSM8K\b",
    r"\bMATH-500\b",
    r"\bHumanEval\+?\b",
    r"\bMBPP\+?\b",
    r"\bSWE-bench(?:\s+(?:Lite|Verified))?\b",
    r"\bWMT\d{2}\b",
    r"\bWikiText-(?:2|103)\b",
    r"\bPenn\s+Treebank\b",
    r"\bMIMIC-(?:III|IV)\b",
    r"\bUK\s+Biobank\b",
    r"\bPubMedQA\b",
    r"\bMedQA\b",
    r"\bHotpotQA\b",
    r"\bNatural\s+Questions\b",
    r"\bMS\s*MARCO\b",
    r"\bBEIR\b",
    r"\bKinetics-\d+\b",
    r"\bLibriSpeech\b",
    r"\bSST-2\b",
    r"\bMNLI\b",
    r"\bARC-(?:Easy|Challenge)\b",
    r"\bHellaSwag\b",
    r"\bTruthfulQA\b",
    r"\bQM9\b",
    r"\bMatBench\b",
    r"\bOC20\b",
]

# Metric patterns: (canonical_metric_name, regex with named groups 'val' and optional 'unit')
METRIC_PATTERNS = [
    ("removal_efficiency", re.compile(
        r"(?:removal|degradation|decolorization|mineralization|photocatalytic)\s+(?:efficiency|rate|ratio|percentage)?\s*"
        r"(?:of|reached|was|is|=|:|achieved|attained)?\s*"
        r"(?P<val>\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*(?P<unit>%)",
        re.I,
    )),
    ("adsorption_capacity", re.compile(
        r"(?:adsorption\s+capacity|maximum\s+adsorption\s+capacity|uptake\s+capacity|q_?(?:e|max|m))\s*"
        r"(?:of|reached|was|is|=|:|achieved)?\s*"
        r"(?P<val>\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*(?P<unit>mg/g|mg\s*[·.]?\s*g-1|mg\s*g\^-1|mmol/g)",
        re.I,
    )),
    ("rate_constant", re.compile(
        r"(?:rate\s+constant|kinetic\s+constant|k_?(?:obs|app|1|2))\s*"
        r"(?:of|reached|was|is|=|:)?\s*"
        r"(?P<val>\d+(?:\.\d+)?(?:e[+-]?\d+|\s*[x×]\s*10\^?[+-]?\d+)?)\s*(?P<unit>min-1|min\^-1|h-1|h\^-1|s-1|s\^-1|g\s*mg-1\s*min-1)",
        re.I,
    )),
    ("bet_surface_area", re.compile(
        r"(?:BET\s+surface\s+area|specific\s+surface\s+area|S_?BET)\s*"
        r"(?:of|was|is|=|:)?\s*"
        r"(?P<val>\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*(?P<unit>m2/g|m\^2/g|m2\s*g-1|m\^2\s*g-1)",
        re.I,
    )),
    ("accuracy", re.compile(
        r"(?:top-1\s+accuracy|top-5\s+accuracy|classification\s+accuracy|test\s+accuracy|accuracy|acc\.?)\s*"
        r"(?:of|reached|was|is|=|:|at|achieved)?\s*"
        r"(?P<val>\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*(?P<unit>%|percent|pp)?",
        re.I,
    )),
    ("f1_score", re.compile(
        r"(?:macro[-\s]?F1|micro[-\s]?F1|weighted[-\s]?F1|F1[-\s]?score|F1)\s*"
        r"(?:of|reached|was|is|=|:|achieved)?\s*"
        r"(?P<val>\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*(?P<unit>%|points|pts)?",
        re.I,
    )),
    ("auc", re.compile(
        r"(?:AUROC|AUPRC|ROC[-\s]?AUC|AUC)\s*"
        r"(?:of|reached|was|is|=|:|achieved)?\s*"
        r"(?P<val>\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*(?P<unit>%)?",
        re.I,
    )),
    ("exact_match", re.compile(
        r"\b(?:exact\s+match|pass@1|pass@k)\s*"
        r"(?:of|reached|was|is|=|:|achieved)?\s*"
        r"(?P<val>\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*(?P<unit>%)?",
        re.I,
    )),
    ("exact_match_abbrev", re.compile(
        r"\bEM\s*(?:of|was|is|=|:)\s*"
        r"(?P<val>\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*(?P<unit>%)?",
    )),
    ("bleu_rouge", re.compile(
        r"\b(?:BLEU(?:-\d)?|ROUGE-[12L]|METEOR|CIDEr|BERTScore)\s*"
        r"(?:of|reached|was|is|=|:|achieved)?\s*"
        r"(?P<val>\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*(?P<unit>points|pts|%)?",
        re.I,
    )),
    ("error_metric", re.compile(
        r"\b(?:RMSE|MAE|MSE|MAPE|WER|CER|perplexity|PPL)\s*"
        r"(?:of|reached|was|is|=|:|achieved)?\s*"
        r"(?P<val>\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*(?P<unit>%|ms|s|mg/L|mg/g|eV|meV|kcal/mol)?",
        re.I,
    )),
    ("r_squared", re.compile(
        r"\b(?:R\^2|R2|coefficient\s+of\s+determination)\s*(?:of|was|is|=|:)?\s*"
        r"(?P<val>0?\.\d+|1\.0+)(?P<unit>)",
        re.I,
    )),
    ("overpotential", re.compile(
        r"\b(?:overpotential|η10|eta_?10)\s*(?:of|was|is|=|:|at)?\s*"
        r"(?P<val>\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*(?P<unit>mV|V)",
        re.I,
    )),
    ("faradaic_efficiency", re.compile(
        r"\b(?:Faradaic\s+efficiency|selectivity|conversion|yield)\s*(?:of|reached|was|is|=|:)?\s*"
        r"(?P<val>\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*(?P<unit>%)",
        re.I,
    )),
    ("latency", re.compile(
        r"\b(?:latency|inference\s+time|runtime|response\s+time)\s*(?:of|was|is|=|:|at)?\s*"
        r"(?P<val>\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*(?P<unit>ms|s|sec|seconds|us|μs)",
        re.I,
    )),
    ("hazard_or_odds_ratio", re.compile(
        r"\b(?:hazard\s+ratio|odds\s+ratio|relative\s+risk)\s*(?:of|was|is|=|:)\s*"
        r"(?P<val>\d+(?:\.\d+)?)(?P<unit>)",
        re.I,
    )),
    ("hazard_or_odds_ratio_abbrev", re.compile(
        r"\b(?:HR|OR|RR)\s*(?:of|was|is|=|:)\s*"
        r"(?P<val>\d+(?:\.\d+)?)(?P<unit>)",
    )),
    ("p_value", re.compile(
        r"\b(?:p[-\s]?value|p)\s*(?P<op>[<>=≤≥])\s*(?P<val>0?\.\d+(?:e-?\d+)?|\d+(?:\.\d+)?e-\d+)(?P<unit>)",
        re.I,
    )),
    # Generic outcome value + scientific unit fallback (excludes mg/L & g/L experimental concentrations/dosages)
    ("generic_measurement", re.compile(
        r"(?P<val>\d+(?:\.\d+)?(?:\s*(?:±|\+/-)\s*\d+(?:\.\d+)?)?)\s*"
        r"(?P<unit>mg/g|mg\s*g-1|mmol/g|min-1|min\^-1|h-1|h\^-1|m2/g|m\^2/g|mW/cm2|mW/cm\^2|mV|eV|GPU-hours|GPU\s+hours|FLOPs)",
        re.I,
    )),
]

# Condition / budget extractors
CONDITION_PATTERNS = [
    ("ph", re.compile(r"\bpH\s*(?:of|=|:|at|was)?\s*(\d+(?:\.\d+)?(?:\s*[-–to]+\s*\d+(?:\.\d+)?)?)", re.I)),
    ("initial_concentration", re.compile(
        r"(?:initial\s+(?:concentration|dye\s+concentration|pollutant\s+concentration)|C_?0)\s*(?:of|=|:|was)?\s*"
        r"(\d+(?:\.\d+)?\s*(?:mg/L|mg\s*L-1|ppm|mM|uM|μM))",
        re.I,
    )),
    ("catalyst_dosage", re.compile(
        r"(?:catalyst\s+dosage|adsorbent\s+dosage|dosage|loading)\s*(?:of|=|:|was)?\s*"
        r"(\d+(?:\.\d+)?\s*(?:g/L|mg/L|mg/mL|mg|g|wt%))",
        re.I,
    )),
    ("temperature", re.compile(
        r"(?:temperature|at|T\s*=)\s*(\d+(?:\.\d+)?\s*(?:°C|℃|degC|K))\b",
        re.I,
    )),
    ("reaction_time", re.compile(
        r"(?:within|after|for|under|irradiation\s+time|reaction\s+time|contact\s+time|duration)\s*(?:of|=|:)?\s*"
        r"(\d+(?:\.\d+)?\s*(?:min|minutes|h|hr|hrs|hours|s|sec))",
        re.I,
    )),
    ("light_source", re.compile(
        r"(\d+\s*W\s+(?:Xe|xenon|UV|LED|mercury|halogen|solar)\s*(?:lamp|light|simulator)?|"
        r"(?:visible|UV|UV-Vis|simulated\s+solar|natural\s+sunlight)\s+light(?:\s*\([^)]+\))?|"
        r"λ\s*[>≥=]\s*\d+\s*nm|\d{3}\s*nm\s*(?:LED|filter|cutoff|cut-off)?)",
        re.I,
    )),
    ("sample_size", re.compile(
        r"\b(?:n|N)\s*=\s*(\d[\d,]*)\b|"
        r"\b(\d[\d,]*)\s+(?:patients|participants|samples|instances|examples|queries|documents|trials|runs|seeds)\b",
        re.I,
    )),
    ("compute_or_cost_budget", re.compile(
        r"(\d+(?:,\d+)*(?:\.\d+)?\s*(?:GPU[- ]hours|TPU[- ]hours|A100|H100|V100|epochs|steps|tokens|queries|API\s+calls|FLOPs|USD|dollars)|"
        r"\$\s*\d+(?:,\d+)*(?:\.\d+)?|"
        r"budget\s*(?:of|=|:)?\s*\d+(?:,\d+)*(?:\.\d+)?\s*[A-Za-z0-9/$%_-]*)",
        re.I,
    )),
    ("split_or_protocol", re.compile(
        r"\b(\d+-fold\s+cross[- ]validation|leave-one-out|train/val/test(?:\s+split)?\s*(?:\d+/\d+/\d+)?|"
        r"zero-shot|\d+-shot|few-shot|randomized\s+controlled\s+trial|RCT|double-blind|"
        r"batch\s+adsorption|continuous[- ]flow|fixed[- ]bed\s+column)\b",
        re.I,
    )),
]

POSITIVE_CUES = re.compile(
    r"\b(?:outperform\w*|improv\w*|increas\w*|enhanc\w*|superior|higher|better|exceed\w*|"
    r"significant\s+(?:gain|improvement|increase|boost|reduction\s+in\s+error)|effective\w*|accelerat\w*|"
    r"synerg\w*|achieved\s+high|boost\w*)\b",
    re.I,
)
NEGATIVE_CUES = re.compile(
    r"\b(?:no\s+significant\s+(?:improvement|gain|difference|effect)|did\s+not\s+(?:improve|outperform|enhance|increase)|"
    r"fail(?:s|ed)?\s+to\s+(?:improve|outperform|generalize|degrade)|degrad(?:ed|es)\s+performance|"
    r"worse\s+than|underperform\w*|lower\s+than\s+(?:the\s+)?baseline|ineffective|detrimental|"
    r"negatively\s+impact\w*|reduces?\s+accuracy|drops?\s+by|no\s+benefit)\b",
    re.I,
)
TRADEOFF_CUES = re.compile(
    r"\b(?:trade-?off|only\s+(?:when|under|at|for)|depends?\s+on|conditional\s+on|at\s+the\s+cost\s+of|"
    r"however|whereas|while\s+improving|mixed\s+results|partially|regime-dependent|sensitive\s+to)\b",
    re.I,
)


def normalize_ws(text):
    return re.sub(r"\s+", " ", text or "").strip()


def normalize_for_hash(text):
    cleaned = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", (text or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def tokenize_content(text):
    tokens = re.findall(r"[a-z0-9\u4e00-\u9fff][a-z0-9_+.-]{1,}", (text or "").lower())
    return [t for t in tokens if t not in STOPWORDS and not t.isdigit()]


def word_shingles(text, k=5):
    words = normalize_for_hash(text).split()
    if len(words) < k:
        return set(words)
    return {" ".join(words[i:i + k]) for i in range(len(words) - k + 1)}


def jaccard(set_a, set_b):
    if not set_a or not set_b:
        return 0.0
    inter = len(set_a & set_b)
    union = len(set_a | set_b)
    return inter / union if union else 0.0


def canonicalize_unit(unit):
    if not unit:
        return ""
    u = normalize_ws(unit).lower()
    u = u.replace("·", " ").replace("percent", "%").replace("sec", "s").replace("seconds", "s")
    u = u.replace("minutes", "min").replace("hours", "h").replace("hrs", "h").replace("hr", "h")
    u = u.replace("m^2/g", "m2/g").replace("m2 g-1", "m2/g").replace("m^2 g-1", "m2/g")
    u = u.replace("mg g-1", "mg/g").replace("mg g^-1", "mg/g").replace("mg l-1", "mg/L")
    u = u.replace("mg/l", "mg/L").replace("g/l", "g/L")
    u = u.replace("min^-1", "min-1").replace("h^-1", "h-1").replace("s^-1", "s-1")
    u = u.replace("mw/cm^2", "mW/cm2").replace("mw/cm2", "mW/cm2")
    u = u.replace("mv", "mV").replace("ev", "eV").replace("mev", "meV")
    u = u.replace("μ", "u")
    return u


def read_json_safe(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return json.load(f), None
    except Exception as exc:
        return None, str(exc)


def write_json_lf(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def extract_contract_keys(output_contract):
    """Extract required top-level keys from flexible Harbor output_contract formats."""
    keys = []
    if isinstance(output_contract, list):
        for item in output_contract:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict) and item.get("name"):
                keys.append(str(item["name"]))
    elif isinstance(output_contract, dict):
        if isinstance(output_contract.get("required"), list):
            keys.extend(str(k) for k in output_contract["required"])
        if isinstance(output_contract.get("required_fields"), list):
            keys.extend(str(k) for k in output_contract["required_fields"])
        if isinstance(output_contract.get("fields"), list):
            for item in output_contract["fields"]:
                if isinstance(item, str):
                    keys.append(item)
                elif isinstance(item, dict) and item.get("name"):
                    keys.append(str(item["name"]))
        elif isinstance(output_contract.get("fields"), dict):
            keys.extend(str(k) for k in output_contract["fields"].keys())
        if isinstance(output_contract.get("properties"), dict) and not keys:
            keys.extend(str(k) for k in output_contract["properties"].keys())
        if not keys:
            # Plain mapping of field_name -> description/type
            for k in output_contract.keys():
                if k not in ("type", "description", "schema_version", "notes", "format"):
                    keys.append(str(k))
    seen = set()
    ordered = []
    for k in keys:
        if k and k not in seen:
            seen.add(k)
            ordered.append(k)
    return ordered


def make_doc_id(rel_path, existing_ids):
    stem = os.path.splitext(os.path.basename(rel_path))[0]
    base = re.sub(r"[^A-Za-z0-9_.-]+", "_", stem).strip("_") or "doc"
    candidate = base
    idx = 2
    while candidate in existing_ids:
        ext = os.path.splitext(rel_path)[1].lstrip(".").lower()
        cand_ext = f"{base}_{ext}" if ext else f"{base}_{idx}"
        if cand_ext not in existing_ids:
            candidate = cand_ext
            break
        candidate = f"{base}_{idx}"
        idx += 1
    existing_ids.add(candidate)
    return candidate


def check_garble_ratio(text):
    if not text:
        return 1.0, 0
    cid_hits = len(re.findall(r"\(cid:\d+\)", text))
    bad_chars = sum(
        1 for ch in text
        if ch == "\ufffd" or (0xE000 <= ord(ch) <= 0xF8FF)
    )
    ratio = (bad_chars + cid_hits * 5) / max(len(text), 1)
    return ratio, cid_hits


def parse_pdf_document(filepath, doc_id, ocr_fallback=False):
    """Multi-backend PDF parser with strict pdf_page tracking and garble/OCR detection."""
    pages_text = []
    tables = []
    backend_used = None
    backend_errors = []

    # Backend 1: PyMuPDF (fitz)
    try:
        import fitz  # type: ignore
        doc = fitz.open(filepath)
        for i, page in enumerate(doc, start=1):
            pages_text.append((i, page.get_text("text") or ""))
        doc.close()
        backend_used = "pymupdf"
    except Exception as exc:
        backend_errors.append(f"pymupdf: {exc}")

    # Backend 2: pdfplumber
    if backend_used is None:
        try:
            import pdfplumber  # type: ignore
            with pdfplumber.open(filepath) as pdf:
                for i, page in enumerate(pdf.pages, start=1):
                    pages_text.append((i, page.extract_text() or ""))
                    try:
                        for t_idx, tbl in enumerate(page.extract_tables() or [], start=1):
                            clean_rows = [
                                [normalize_ws(cell or "") for cell in row]
                                for row in tbl if row
                            ]
                            if clean_rows:
                                tables.append({
                                    "table_id": f"p{i}_tbl{t_idx}",
                                    "pdf_page": i,
                                    "headers": clean_rows[0],
                                    "rows": clean_rows[1:],
                                })
                    except Exception:
                        pass
            backend_used = "pdfplumber"
        except Exception as exc:
            backend_errors.append(f"pdfplumber: {exc}")

    # Backend 3: pypdf / PyPDF2
    if backend_used is None:
        for mod_name in ("pypdf", "PyPDF2"):
            try:
                mod = __import__(mod_name)
                reader = mod.PdfReader(filepath)
                for i, page in enumerate(reader.pages, start=1):
                    pages_text.append((i, page.extract_text() or ""))
                backend_used = mod_name
                break
            except Exception as exc:
                backend_errors.append(f"{mod_name}: {exc}")

    # Backend 4: pdftotext CLI
    if backend_used is None and shutil.which("pdftotext"):
        try:
            proc = subprocess.run(
                ["pdftotext", "-layout", filepath, "-"],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout is not None:
                raw_pages = proc.stdout.split("\f")
                if raw_pages and not raw_pages[-1].strip():
                    raw_pages = raw_pages[:-1]
                for i, ptxt in enumerate(raw_pages, start=1):
                    pages_text.append((i, ptxt))
                backend_used = "pdftotext"
            else:
                backend_errors.append(f"pdftotext rc={proc.returncode}")
        except Exception as exc:
            backend_errors.append(f"pdftotext: {exc}")

    if backend_used is None:
        return {
            "source_document_id": doc_id,
            "locator_scheme": "pdf_page",
            "page_count": 0,
            "paragraphs": [],
            "tables": [],
            "readability_status": "unreadable",
            "unreadable_pages": [],
            "ocr_attempted": False,
            "backend_used": None,
            "errors": backend_errors or ["No PDF extraction backend available"],
            "raw_metadata": {},
        }

    # Check page readability & optional OCR fallback
    paragraphs = []
    unreadable_pages = []
    ocr_attempted = False
    can_ocr = bool(shutil.which("pdftoppm") and shutil.which("tesseract"))

    for page_num, ptxt in pages_text:
        ratio, cid_hits = check_garble_ratio(ptxt)
        stripped = ptxt.strip()
        needs_ocr = (len(stripped) < 25) or (ratio > 0.12) or (cid_hits >= 5)

        if needs_ocr and ocr_fallback and can_ocr:
            ocr_attempted = True
            try:
                with tempfile.TemporaryDirectory() as tmpd:
                    prefix = os.path.join(tmpd, "page")
                    subprocess.run(
                        ["pdftoppm", "-f", str(page_num), "-l", str(page_num), "-png", filepath, prefix],
                        capture_output=True,
                        timeout=30,
                        check=False,
                    )
                    pngs = sorted(fn for fn in os.listdir(tmpd) if fn.endswith(".png"))
                    if pngs:
                        ocr_proc = subprocess.run(
                            ["tesseract", os.path.join(tmpd, pngs[0]), "stdout"],
                            capture_output=True,
                            text=True,
                            timeout=30,
                            check=False,
                        )
                        if ocr_proc.returncode == 0 and len(ocr_proc.stdout.strip()) > len(stripped):
                            ptxt = ocr_proc.stdout
                            stripped = ptxt.strip()
                            ratio, cid_hits = check_garble_ratio(ptxt)
                            needs_ocr = (len(stripped) < 25) or (ratio > 0.12)
            except Exception:
                pass

        if needs_ocr:
            unreadable_pages.append({
                "pdf_page": page_num,
                "reason": "empty_or_scanned_page" if len(stripped) < 25 else "garbled_cid_or_pua_text",
                "garble_ratio": round(ratio, 4),
                "cid_hits": cid_hits,
                "marker": "[OCR_REQUIRED]" if len(stripped) < 25 else "[UNREADABLE]",
            })

        if stripped:
            raw_blocks = re.split(r"\n\s*\n+", ptxt)
            para_idx = 0
            for blk in raw_blocks:
                clean_blk = normalize_ws(blk)
                if len(clean_blk) < 3:
                    continue
                para_idx += 1
                paragraphs.append({
                    "paragraph_id": f"p{page_num}_para{para_idx}",
                    "section": f"Page {page_num}",
                    "pdf_page": page_num,
                    "line_start": None,
                    "line_end": None,
                    "text": clean_blk,
                    "explicit_id": False,
                })

    if not paragraphs:
        readability = "unreadable"
    elif unreadable_pages:
        readability = "partial_unreadable"
    else:
        readability = "readable"

    return {
        "source_document_id": doc_id,
        "locator_scheme": "pdf_page",
        "page_count": len(pages_text),
        "paragraphs": paragraphs,
        "tables": tables,
        "readability_status": readability,
        "unreadable_pages": unreadable_pages,
        "ocr_attempted": ocr_attempted,
        "backend_used": backend_used,
        "errors": backend_errors if readability == "unreadable" else [],
        "raw_metadata": {},
    }


def _strip_ns(tag):
    return tag.split("}", 1)[-1] if "}" in tag else tag


def parse_xml_jats_document(filepath, doc_id):
    """Parse JATS XML or generic scientific XML without ever assigning pdf_page."""
    try:
        tree = ET.parse(filepath)
        root = tree.getroot()
    except Exception as exc:
        return {
            "source_document_id": doc_id,
            "locator_scheme": "jats_xml_para",
            "page_count": None,
            "paragraphs": [],
            "tables": [],
            "readability_status": "unreadable",
            "unreadable_pages": [],
            "backend_used": "xml.etree",
            "errors": [f"XML parse error: {exc}"],
            "raw_metadata": {},
        }

    meta = {}
    paragraphs = []
    tables = []
    p_counter = 0
    t_counter = 0

    for elem in root.iter():
        tag = _strip_ns(elem.tag).lower()
        if tag == "article-title" and "title" not in meta:
            meta["title"] = normalize_ws("".join(elem.itertext()))
        elif tag == "article-id" and elem.attrib.get("pub-id-type", "").lower() == "doi":
            meta["doi"] = normalize_ws("".join(elem.itertext()))
        elif tag == "year" and "year" not in meta:
            yr = normalize_ws("".join(elem.itertext()))
            if re.match(r"^(19|20)\d{2}$", yr):
                meta["year"] = yr

    def walk(node, current_section="Document"):
        nonlocal p_counter, t_counter
        tag = _strip_ns(node.tag).lower()
        sec_title = current_section
        if tag in ("sec", "abstract", "section"):
            if tag == "abstract":
                sec_title = "Abstract"
            for child in node:
                if _strip_ns(child.tag).lower() in ("title", "label"):
                    t = normalize_ws("".join(child.itertext()))
                    if t:
                        sec_title = t
                        break
        if tag in ("table-wrap", "table"):
            t_counter += 1
            tid = node.attrib.get("id") or f"jats_tbl{t_counter:03d}"
            rows = []
            for tr in node.iter():
                if _strip_ns(tr.tag).lower() == "tr":
                    row = [
                        normalize_ws("".join(td.itertext()))
                        for td in tr
                        if _strip_ns(td.tag).lower() in ("td", "th")
                    ]
                    if row:
                        rows.append(row)
            if rows:
                tables.append({
                    "table_id": tid,
                    "pdf_page": None,
                    "headers": rows[0],
                    "rows": rows[1:],
                })
            return

        if tag in ("p", "paragraph"):
            txt = normalize_ws("".join(node.itertext()))
            if txt:
                p_counter += 1
                xml_id = node.attrib.get("id") or node.attrib.get("{http://www.w3.org/XML/1998/namespace}id")
                paragraphs.append({
                    "paragraph_id": xml_id if xml_id else f"jats_p{p_counter:03d}",
                    "section": sec_title,
                    "pdf_page": None,
                    "line_start": None,
                    "line_end": None,
                    "text": txt,
                    "explicit_id": bool(xml_id),
                })
            return

        for child in node:
            walk(child, sec_title)

    walk(root)

    # Also store table text as paragraphs if XML had table-only data
    for tbl in tables:
        if tbl.get("headers") or tbl.get("rows"):
            row_lines = [" | ".join(tbl["headers"])] + [" | ".join(r) for r in tbl["rows"]]
            paragraphs.append({
                "paragraph_id": tbl["table_id"],
                "section": "Table",
                "pdf_page": None,
                "line_start": None,
                "line_end": None,
                "text": " ; ".join(row_lines),
                "explicit_id": True,
            })

    return {
        "source_document_id": doc_id,
        "locator_scheme": "jats_xml_para",
        "page_count": None,
        "paragraphs": paragraphs,
        "tables": tables,
        "readability_status": "readable" if paragraphs else "unreadable",
        "unreadable_pages": [],
        "backend_used": "xml.etree",
        "errors": [] if paragraphs else ["No paragraph elements extracted from XML"],
        "raw_metadata": meta,
    }


def _extract_markdown_tables(lines):
    tables = []
    i = 0
    t_idx = 0
    while i < len(lines):
        line = lines[i].strip()
        if "|" in line and i + 1 < len(lines):
            sep = lines[i + 1].strip()
            if re.match(r"^\|?[\s:|-]+\|[\s:|-]*$", sep) and "-" in sep:
                t_idx += 1
                header = [c.strip() for c in line.strip("|").split("|")]
                rows = []
                start_line = i + 1
                j = i + 2
                while j < len(lines) and "|" in lines[j].strip():
                    row = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                    rows.append(row)
                    j += 1
                tables.append({
                    "table_id": f"md_tbl{t_idx:03d}",
                    "pdf_page": None,
                    "line_start": start_line,
                    "line_end": j,
                    "headers": header,
                    "rows": rows,
                })
                i = j
                continue
        i += 1
    return tables


def parse_markdown_or_text_document(filepath, doc_id, is_markdown=True):
    """Parse Markdown or plain text, preserving explicit inline paragraph IDs."""
    with open(filepath, "r", encoding="utf-8", errors="replace") as f:
        raw_text = f.read()

    lines = raw_text.splitlines()
    tables = _extract_markdown_tables(lines) if is_markdown else []
    paragraphs = []
    meta = {}
    current_section = "Document"
    buf = []
    buf_start = 1
    p_counter = 0
    pending_explicit_id = None

    def flush(end_line):
        nonlocal buf, p_counter, pending_explicit_id
        if not buf:
            return
        joined = "\n".join(buf).strip()
        buf = []
        if not joined:
            pending_explicit_id = None
            return
        # Check inline prefix like [P1] or [para_02]
        explicit_id = pending_explicit_id
        pending_explicit_id = None
        m = re.match(r"^\[([A-Za-z][A-Za-z0-9_.-]{0,28})\]\s+(.+)$", joined, re.S)
        if m:
            explicit_id = m.group(1)
            joined = m.group(2).strip()
        clean_txt = normalize_ws(joined)
        if not clean_txt:
            return
        p_counter += 1
        prefix = "md_p" if is_markdown else "txt_p"
        paragraphs.append({
            "paragraph_id": explicit_id if explicit_id else f"{prefix}{p_counter:03d}",
            "section": current_section,
            "pdf_page": None,
            "line_start": buf_start,
            "line_end": end_line,
            "text": clean_txt,
            "explicit_id": bool(explicit_id),
        })

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        # HTML comment paragraph ID tag: <!-- paragraph_id: P1 -->
        cm = re.match(r"^<!--\s*(?:paragraph_id|para_id|id)\s*[:=]\s*([A-Za-z0-9_.-]+)\s*-->$", stripped)
        if cm:
            flush(idx - 1)
            pending_explicit_id = cm.group(1)
            continue

        hm = re.match(r"^(#{1,6})\s+(.+?)\s*#*$", stripped) if is_markdown else None
        if hm:
            flush(idx - 1)
            heading = normalize_ws(hm.group(2))
            if len(hm.group(1)) == 1 and "title" not in meta:
                meta["title"] = heading
            current_section = heading
            continue

        if not stripped:
            flush(idx - 1)
            continue

        if not buf:
            buf_start = idx
        buf.append(line)

    flush(len(lines))

    return {
        "source_document_id": doc_id,
        "locator_scheme": "markdown_section_para" if is_markdown else "text_para",
        "page_count": None,
        "paragraphs": paragraphs,
        "tables": tables,
        "readability_status": "readable" if paragraphs else "unreadable",
        "unreadable_pages": [],
        "backend_used": "stdlib_text",
        "errors": [] if paragraphs else ["Empty text document"],
        "raw_metadata": meta,
    }


def parse_tex_document(filepath, doc_id):
    """Parse LaTeX source preserving section structure and tabular blocks."""
    with open(filepath, "r", encoding="utf-8", errors="replace") as f:
        raw_text = f.read()

    meta = {}
    tm = re.search(r"\\title\{([^}]+)\}", raw_text)
    if tm:
        meta["title"] = normalize_ws(tm.group(1))

    # Strip comment lines
    clean_lines = []
    for line in raw_text.splitlines():
        clean_lines.append(re.sub(r"(?<!\\)%.*$", "", line))

    paragraphs = []
    tables = []
    current_section = "Preamble"
    buf = []
    buf_start = 1
    p_counter = 0
    t_counter = 0

    def flush(end_line):
        nonlocal buf, p_counter
        if not buf:
            return
        text = normalize_ws(" ".join(buf))
        buf = []
        # Skip pure preamble commands
        if current_section == "Preamble" and text.startswith("\\"):
            return
        # Unwrap common formatting macros while keeping text & math intact
        text = re.sub(r"\\(?:textbf|textit|emph|text|textrm|mathrm)\{([^}]*)\}", r"\1", text)
        text = normalize_ws(text)
        if len(text) < 3:
            return
        p_counter += 1
        paragraphs.append({
            "paragraph_id": f"tex_p{p_counter:03d}",
            "section": current_section,
            "pdf_page": None,
            "line_start": buf_start,
            "line_end": end_line,
            "text": text,
            "explicit_id": False,
        })

    in_tabular = False
    tab_buf = []
    for idx, line in enumerate(clean_lines, start=1):
        s = line.strip()
        if "\\begin{document}" in s:
            flush(idx - 1)
            current_section = "Document"
            continue
        if "\\begin{abstract}" in s:
            flush(idx - 1)
            current_section = "Abstract"
            continue
        if "\\end{abstract}" in s:
            flush(idx - 1)
            current_section = "Body"
            continue
        sm = re.match(r"\\(?:sub)*section\*?\{([^}]+)\}", s)
        if sm:
            flush(idx - 1)
            current_section = normalize_ws(sm.group(1))
            continue
        if "\\begin{tabular}" in s:
            flush(idx - 1)
            in_tabular = True
            tab_buf = []
            continue
        if "\\end{tabular}" in s and in_tabular:
            in_tabular = False
            t_counter += 1
            rows = []
            for rline in " ".join(tab_buf).split("\\\\"):
                rline = re.sub(r"\\(?:hline|toprule|midrule|bottomrule|cline\{[^}]*\})", "", rline).strip()
                if "&" in rline:
                    rows.append([normalize_ws(c) for c in rline.split("&")])
            if rows:
                tables.append({
                    "table_id": f"tex_tbl{t_counter:03d}",
                    "pdf_page": None,
                    "headers": rows[0],
                    "rows": rows[1:],
                })
                p_counter += 1
                paragraphs.append({
                    "paragraph_id": f"tex_tbl{t_counter:03d}",
                    "section": current_section,
                    "pdf_page": None,
                    "line_start": idx,
                    "line_end": idx,
                    "text": " ; ".join(" | ".join(r) for r in rows),
                    "explicit_id": False,
                })
            continue
        if in_tabular:
            tab_buf.append(s)
            continue
        if not s:
            flush(idx - 1)
            continue
        if not buf:
            buf_start = idx
        buf.append(s)

    flush(len(clean_lines))

    return {
        "source_document_id": doc_id,
        "locator_scheme": "tex_section_para",
        "page_count": None,
        "paragraphs": paragraphs,
        "tables": tables,
        "readability_status": "readable" if paragraphs else "unreadable",
        "unreadable_pages": [],
        "backend_used": "stdlib_tex",
        "errors": [] if paragraphs else ["No content extracted from LaTeX"],
        "raw_metadata": meta,
    }


def parse_docx_document(filepath, doc_id):
    """Zero-dependency DOCX parser via zipfile + word/document.xml."""
    try:
        with zipfile.ZipFile(filepath, "r") as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
    except Exception as exc:
        return {
            "source_document_id": doc_id,
            "locator_scheme": "docx_para",
            "page_count": None,
            "paragraphs": [],
            "tables": [],
            "readability_status": "unreadable",
            "unreadable_pages": [],
            "backend_used": "stdlib_zipfile_xml",
            "errors": [f"DOCX parse error: {exc}"],
            "raw_metadata": {},
        }

    paragraphs = []
    tables = []
    p_counter = 0
    t_counter = 0
    body = None
    for child in root:
        if _strip_ns(child.tag) == "body":
            body = child
            break
    if body is None:
        body = root

    for child in body:
        tag = _strip_ns(child.tag)
        if tag == "p":
            txt = normalize_ws("".join(t.text or "" for t in child.iter() if _strip_ns(t.tag) == "t"))
            if txt:
                p_counter += 1
                paragraphs.append({
                    "paragraph_id": f"docx_p{p_counter:03d}",
                    "section": "Document",
                    "pdf_page": None,
                    "line_start": None,
                    "line_end": None,
                    "text": txt,
                    "explicit_id": False,
                })
        elif tag == "tbl":
            t_counter += 1
            rows = []
            for tr in child:
                if _strip_ns(tr.tag) == "tr":
                    row = []
                    for tc in tr:
                        if _strip_ns(tc.tag) == "tc":
                            cell_txt = normalize_ws(
                                "".join(t.text or "" for t in tc.iter() if _strip_ns(t.tag) == "t")
                            )
                            row.append(cell_txt)
                    if row:
                        rows.append(row)
            if rows:
                tables.append({
                    "table_id": f"docx_tbl{t_counter:03d}",
                    "pdf_page": None,
                    "headers": rows[0],
                    "rows": rows[1:],
                })
                paragraphs.append({
                    "paragraph_id": f"docx_tbl{t_counter:03d}",
                    "section": "Table",
                    "pdf_page": None,
                    "line_start": None,
                    "line_end": None,
                    "text": " ; ".join(" | ".join(r) for r in rows),
                    "explicit_id": False,
                })

    return {
        "source_document_id": doc_id,
        "locator_scheme": "docx_para",
        "page_count": None,
        "paragraphs": paragraphs,
        "tables": tables,
        "readability_status": "readable" if paragraphs else "unreadable",
        "unreadable_pages": [],
        "backend_used": "stdlib_zipfile_xml",
        "errors": [] if paragraphs else ["Empty DOCX body"],
        "raw_metadata": {},
    }


def parse_csv_tsv_document(filepath, doc_id, delimiter=","):
    rows = []
    try:
        with open(filepath, "r", encoding="utf-8", errors="replace", newline="") as f:
            reader = csv.reader(f, delimiter=delimiter)
            for row in reader:
                if any(c.strip() for c in row):
                    rows.append([normalize_ws(c) for c in row])
    except Exception as exc:
        return {
            "source_document_id": doc_id,
            "locator_scheme": "table_row",
            "page_count": None,
            "paragraphs": [],
            "tables": [],
            "readability_status": "unreadable",
            "unreadable_pages": [],
            "backend_used": "stdlib_csv",
            "errors": [str(exc)],
            "raw_metadata": {},
        }

    headers = rows[0] if rows else []
    data_rows = rows[1:] if len(rows) > 1 else []
    paragraphs = []
    for idx, r in enumerate(data_rows, start=1):
        pairs = [f"{headers[i]}={r[i]}" if i < len(headers) else r[i] for i in range(len(r))]
        paragraphs.append({
            "paragraph_id": f"row_{idx:03d}",
            "section": "Table",
            "pdf_page": None,
            "line_start": idx + 1,
            "line_end": idx + 1,
            "text": "; ".join(pairs),
            "explicit_id": False,
        })

    return {
        "source_document_id": doc_id,
        "locator_scheme": "table_row",
        "page_count": None,
        "paragraphs": paragraphs,
        "tables": [{"table_id": "tbl_001", "pdf_page": None, "headers": headers, "rows": data_rows}] if headers else [],
        "readability_status": "readable" if rows else "unreadable",
        "unreadable_pages": [],
        "backend_used": "stdlib_csv",
        "errors": [] if rows else ["Empty CSV/TSV"],
        "raw_metadata": {},
    }


class _SimpleHTMLParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks = []
        self._cur_tag = None
        self._buf = []
        self._section = "Document"
        self.title = None

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in ("p", "h1", "h2", "h3", "h4", "title", "li", "tr"):
            self._flush()
            self._cur_tag = t
            self._cur_attrs = dict(attrs)

    def handle_endtag(self, tag):
        if tag.lower() == self._cur_tag:
            self._flush()
            self._cur_tag = None

    def handle_data(self, data):
        if self._cur_tag:
            self._buf.append(data)

    def _flush(self):
        txt = normalize_ws("".join(self._buf))
        self._buf = []
        if not txt or not self._cur_tag:
            return
        if self._cur_tag == "title":
            self.title = txt
        elif self._cur_tag in ("h1", "h2", "h3", "h4"):
            self._section = txt
            if self._cur_tag == "h1" and not self.title:
                self.title = txt
        else:
            self.blocks.append((self._section, self._cur_attrs.get("id"), txt))


def parse_html_document(filepath, doc_id):
    with open(filepath, "r", encoding="utf-8", errors="replace") as f:
        raw = f.read()
    parser = _SimpleHTMLParser()
    parser.feed(raw)
    paragraphs = []
    for idx, (sec, elem_id, txt) in enumerate(parser.blocks, start=1):
        paragraphs.append({
            "paragraph_id": elem_id if elem_id else f"html_p{idx:03d}",
            "section": sec,
            "pdf_page": None,
            "line_start": None,
            "line_end": None,
            "text": txt,
            "explicit_id": bool(elem_id),
        })
    return {
        "source_document_id": doc_id,
        "locator_scheme": "html_para",
        "page_count": None,
        "paragraphs": paragraphs,
        "tables": [],
        "readability_status": "readable" if paragraphs else "unreadable",
        "unreadable_pages": [],
        "backend_used": "stdlib_html",
        "errors": [] if paragraphs else ["No text blocks extracted from HTML"],
        "raw_metadata": {"title": parser.title} if parser.title else {},
    }


def parse_single_json_paper(obj, fallback_doc_id):
    """Parse one structured paper dict, preserving exact source_document_id and paragraph_id."""
    doc_id = (
        obj.get("source_document_id")
        or obj.get("document_id")
        or obj.get("doc_id")
        or obj.get("paper_id")
        or obj.get("id")
        or fallback_doc_id
    )
    doc_id = str(doc_id)

    meta = {}
    for mk in ("title", "doi", "year", "authors", "venue", "journal", "source_url"):
        if obj.get(mk) is not None:
            meta[mk] = obj[mk]

    paragraphs = []
    tables = []
    p_counter = 0

    def add_para(text, pid=None, section="Document", explicit=False):
        nonlocal p_counter
        clean = normalize_ws(text)
        if not clean:
            return
        p_counter += 1
        paragraphs.append({
            "paragraph_id": str(pid) if pid else f"json_p{p_counter:03d}",
            "section": str(section or "Document"),
            "pdf_page": None,
            "line_start": None,
            "line_end": None,
            "text": clean,
            "explicit_id": bool(pid) or explicit,
        })

    if isinstance(obj.get("abstract"), str) and obj["abstract"].strip():
        add_para(obj["abstract"], pid="abstract", section="Abstract", explicit=True)

    # Direct paragraphs array
    if isinstance(obj.get("paragraphs"), list):
        for item in obj["paragraphs"]:
            if isinstance(item, str):
                add_para(item)
            elif isinstance(item, dict):
                pid = item.get("paragraph_id") or item.get("para_id") or item.get("id")
                sec = item.get("section") or item.get("heading") or "Body"
                txt = item.get("text") or item.get("content") or item.get("body") or ""
                add_para(txt, pid=pid, section=sec, explicit=bool(pid))

    # Sections array
    if isinstance(obj.get("sections"), list):
        for s_idx, sec in enumerate(obj["sections"], start=1):
            if not isinstance(sec, dict):
                continue
            sec_name = sec.get("title") or sec.get("heading") or sec.get("name") or f"Section {s_idx}"
            if isinstance(sec.get("paragraphs"), list):
                for p_item in sec["paragraphs"]:
                    if isinstance(p_item, str):
                        add_para(p_item, section=sec_name)
                    elif isinstance(p_item, dict):
                        pid = p_item.get("paragraph_id") or p_item.get("para_id") or p_item.get("id")
                        txt = p_item.get("text") or p_item.get("content") or ""
                        add_para(txt, pid=pid, section=sec_name, explicit=bool(pid))
            elif isinstance(sec.get("text"), str):
                pid = sec.get("paragraph_id") or sec.get("id")
                add_para(sec["text"], pid=pid, section=sec_name, explicit=bool(pid))

    # Flat body/text/content string fallback
    if not paragraphs:
        for field in ("body", "text", "content", "full_text"):
            val = obj.get(field)
            if isinstance(val, str) and val.strip():
                for chunk in re.split(r"\n\s*\n+", val):
                    add_para(chunk, section=field.capitalize())
                break

    # Structured tables in JSON
    if isinstance(obj.get("tables"), list):
        for t_idx, tbl in enumerate(obj["tables"], start=1):
            if isinstance(tbl, dict):
                tid = str(tbl.get("table_id") or tbl.get("id") or f"json_tbl{t_idx:03d}")
                headers = [normalize_ws(str(h)) for h in (tbl.get("headers") or tbl.get("columns") or [])]
                rows = [
                    [normalize_ws(str(c)) for c in r] if isinstance(r, list) else [normalize_ws(str(r))]
                    for r in (tbl.get("rows") or tbl.get("data") or [])
                ]
                tables.append({"table_id": tid, "pdf_page": None, "headers": headers, "rows": rows})
                if headers or rows:
                    row_strs = ([" | ".join(headers)] if headers else []) + [" | ".join(r) for r in rows]
                    add_para(" ; ".join(row_strs), pid=tid, section="Table", explicit=True)

    return {
        "source_document_id": doc_id,
        "locator_scheme": "json_para",
        "page_count": None,
        "paragraphs": paragraphs,
        "tables": tables,
        "readability_status": "readable" if paragraphs else "unreadable",
        "unreadable_pages": [],
        "backend_used": "stdlib_json",
        "errors": [] if paragraphs else ["No text/paragraphs found in JSON document"],
        "raw_metadata": meta,
    }


def parse_json_file(filepath, fallback_doc_id):
    """Parse a JSON file that may contain either a single paper or a bundle of papers."""
    data, err = read_json_safe(filepath)
    if err is not None:
        return [{
            "source_document_id": fallback_doc_id,
            "locator_scheme": "json_para",
            "page_count": None,
            "paragraphs": [],
            "tables": [],
            "readability_status": "unreadable",
            "unreadable_pages": [],
            "backend_used": "stdlib_json",
            "errors": [f"JSON parse error: {err}"],
            "raw_metadata": {},
        }]

    if isinstance(data, list) and all(isinstance(x, dict) for x in data) and data:
        return [
            parse_single_json_paper(item, f"{fallback_doc_id}_{i:02d}")
            for i, item in enumerate(data, start=1)
        ]

    if isinstance(data, dict):
        for bundle_key in ("documents", "papers", "articles", "corpus"):
            if isinstance(data.get(bundle_key), list) and data[bundle_key] and isinstance(data[bundle_key][0], dict):
                return [
                    parse_single_json_paper(item, f"{fallback_doc_id}_{i:02d}")
                    for i, item in enumerate(data[bundle_key], start=1)
                ]
        return [parse_single_json_paper(data, fallback_doc_id)]

    return [{
        "source_document_id": fallback_doc_id,
        "locator_scheme": "json_para",
        "page_count": None,
        "paragraphs": [],
        "tables": [],
        "readability_status": "unreadable",
        "unreadable_pages": [],
        "backend_used": "stdlib_json",
        "errors": ["Unsupported JSON root structure"],
        "raw_metadata": {},
    }]


def extract_metadata_from_paragraphs(paragraphs, raw_meta, rel_path):
    """Extract title, DOI, year strictly from actual document text/metadata (never blindly from filename)."""
    full_head = "\n".join(p["text"] for p in paragraphs[:6])
    full_text = "\n".join(p["text"] for p in paragraphs)

    title = normalize_ws(str(raw_meta.get("title") or ""))
    if not title and paragraphs:
        for p in paragraphs[:3]:
            cand = p["text"].split(". ")[0].strip()
            if 10 <= len(cand) <= 240:
                title = cand
                break

    doi = normalize_ws(str(raw_meta.get("doi") or ""))
    if not doi:
        dm = re.search(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b", full_text)
        if dm:
            doi = dm.group(1).rstrip(".,;)")

    year = str(raw_meta.get("year") or "").strip()
    if not re.match(r"^(19|20)\d{2}$", year):
        ym = re.search(r"\b((?:199|20[0-3])\d)\b", full_head)
        year = ym.group(1) if ym else ""

    return {
        "title": title or "[NOT_REPORTED]",
        "doi": doi.lower() if doi else None,
        "year": year or "[NOT_REPORTED]",
        "authors": raw_meta.get("authors") or "[NOT_REPORTED]",
        "venue": raw_meta.get("venue") or raw_meta.get("journal") or "[NOT_REPORTED]",
        "source_file": rel_path,
    }


def split_sentences(text):
    # Preserve decimal numbers like 94.2% while splitting sentences cleanly
    parts = re.split(r"(?<=[.!?。！？])\s+(?=[A-Z0-9\u4e00-\u9fff\[(])", text)
    return [normalize_ws(p) for p in parts if normalize_ws(p)]


def classify_direction(sentence):
    has_neg = bool(NEGATIVE_CUES.search(sentence))
    # Mask negative cue spans before testing positive cues so phrases like
    # "no significant improvement" or "did not outperform" are NOT double-matched as positive!
    masked_for_pos = NEGATIVE_CUES.sub(" ", sentence) if has_neg else sentence
    has_pos = bool(POSITIVE_CUES.search(masked_for_pos))
    has_tr = bool(TRADEOFF_CUES.search(sentence))
    if has_neg and has_pos:
        return "tradeoff_or_conditional"
    if has_neg:
        return "negative_or_no_effect"
    if has_tr and has_pos:
        return "tradeoff_or_conditional"
    if has_pos:
        return "positive_improvement"
    if has_tr:
        return "tradeoff_or_conditional"
    return "neutral_descriptive"


def extract_document_signals(doc):
    """Extract metrics, datasets, materials, pollutants, budgets, methods, findings, assumptions, limitations."""
    doc_id = doc["source_document_id"]
    paragraphs = doc["paragraphs"]

    signals = {
        "metrics": [],
        "datasets_or_cohorts": [],
        "materials": [],
        "pollutants_or_dyes": [],
        "budgets_and_conditions": [],
        "tasks_and_questions": [],
        "methods": [],
        "findings": [],
        "assumptions": [],
        "limitations": [],
    }

    seen_metric_keys = set()
    seen_entity_keys = set()

    for para in paragraphs:
        pid = para["paragraph_id"]
        sec = para.get("section", "Document")
        page = para.get("pdf_page")
        text = para["text"]
        sec_low = sec.lower()
        has_chem_ctx = bool(CHEM_CONTEXT_RE.search(text))

        # 1. Metrics & quantitative findings
        for m_name, pat in METRIC_PATTERNS:
            canon_m_name = m_name[:-7] if m_name.endswith("_abbrev") else m_name
            for m in pat.finditer(text):
                raw_val = normalize_ws(m.group("val"))
                raw_unit = normalize_ws(m.group("unit") or "")
                canon_unit = canonicalize_unit(raw_unit)
                span_start = max(0, m.start() - 60)
                span_end = min(len(text), m.end() + 60)
                quote = text[span_start:span_end].strip()
                m_key = (pid, canon_m_name, raw_val, canon_unit)
                if m_key in seen_metric_keys:
                    continue
                # Avoid duplicating a specific metric with generic_measurement at the same value/unit
                if canon_m_name == "generic_measurement" and any(
                    k[0] == pid and k[2] == raw_val and k[3] == canon_unit for k in seen_metric_keys
                ):
                    continue
                seen_metric_keys.add(m_key)
                signals["metrics"].append({
                    "metric": canon_m_name,
                    "raw_value": raw_val,
                    "numeric_value": _parse_leading_float(raw_val),
                    "raw_unit": raw_unit,
                    "canonical_unit": canon_unit,
                    "source_document_id": doc_id,
                    "paragraph_id": pid,
                    "section": sec,
                    "pdf_page": page,
                    "quote": quote,
                })

        # 2. Datasets / cohorts
        for ds_pat in KNOWN_DATASETS:
            for m in re.finditer(ds_pat, text):
                val = normalize_ws(m.group(0))
                ek = ("ds", val.lower(), pid)
                if ek not in seen_entity_keys:
                    seen_entity_keys.add(ek)
                    signals["datasets_or_cohorts"].append({
                        "name": val,
                        "canonical": val.lower(),
                        "source_document_id": doc_id,
                        "paragraph_id": pid,
                        "section": sec,
                        "pdf_page": page,
                        "quote": _snippet(text, m.start(), m.end()),
                    })
        for ctx_pat in (
            re.compile(r"\b(?:evaluated|tested|trained|validated)\s+on\s+(?:the\s+)?([A-Z][A-Za-z0-9_+-]*(?:\s+[A-Z0-9][A-Za-z0-9_+-]*){0,2})\s+(?:dataset|benchmark|cohort|corpus)", re.I),
            re.compile(r"\b(?:dataset|benchmark|cohort|corpus)\s*(?::|=|\bis\b|\bwas\b|\bnamed\b)\s*([A-Z][A-Za-z0-9_+.-]*(?:\s+[A-Za-z0-9_+.-]+){0,2})"),
        ):
            for m in ctx_pat.finditer(text):
                val = normalize_ws(m.group(1)).rstrip(".,;:")
                if len(val) >= 2 and val.lower() not in STOPWORDS:
                    ek = ("ds", val.lower(), pid)
                    if ek not in seen_entity_keys:
                        seen_entity_keys.add(ek)
                        signals["datasets_or_cohorts"].append({
                            "name": val,
                            "canonical": val.lower(),
                            "source_document_id": doc_id,
                            "paragraph_id": pid,
                            "section": sec,
                            "pdf_page": page,
                            "quote": _snippet(text, m.start(), m.end()),
                        })

        # 3. Materials / catalysts / adsorbents
        for mat_pat in KNOWN_MATERIALS:
            for m in re.finditer(mat_pat, text):
                val = normalize_ws(m.group(0))
                ek = ("mat", val.lower(), pid)
                if ek not in seen_entity_keys:
                    seen_entity_keys.add(ek)
                    signals["materials"].append({
                        "name": val,
                        "canonical": val.lower(),
                        "source_document_id": doc_id,
                        "paragraph_id": pid,
                        "section": sec,
                        "pdf_page": page,
                        "quote": _snippet(text, m.start(), m.end()),
                    })

        # 4. Pollutants & dyes (full names case-insensitive; short abbreviations strictly case-sensitive)
        for pol_canon, (full_pat, abbrev_pat) in KNOWN_POLLUTANTS.items():
            matches = []
            if full_pat:
                matches.extend(re.finditer(full_pat, text, re.I))
            if abbrev_pat:
                matches.extend(re.finditer(abbrev_pat, text))
            for m in matches:
                matched = m.group(0)
                if matched in SHORT_ABBREV_POLLUTANTS and not has_chem_ctx:
                    continue
                ek = ("pol", pol_canon.lower(), pid)
                if ek not in seen_entity_keys:
                    seen_entity_keys.add(ek)
                    signals["pollutants_or_dyes"].append({
                        "name": pol_canon,
                        "matched_text": matched,
                        "canonical": pol_canon.lower(),
                        "source_document_id": doc_id,
                        "paragraph_id": pid,
                        "section": sec,
                        "pdf_page": page,
                        "quote": _snippet(text, m.start(), m.end()),
                    })

        # 5. Budgets & experimental conditions
        for c_kind, c_pat in CONDITION_PATTERNS:
            for m in c_pat.finditer(text):
                val = normalize_ws(next((g for g in m.groups() if g), m.group(0)))
                ck = ("cond", c_kind, val.lower(), pid)
                if ck not in seen_entity_keys:
                    seen_entity_keys.add(ck)
                    signals["budgets_and_conditions"].append({
                        "kind": c_kind,
                        "value": val,
                        "source_document_id": doc_id,
                        "paragraph_id": pid,
                        "section": sec,
                        "pdf_page": page,
                        "quote": _snippet(text, m.start(), m.end()),
                    })

        # 6. Sentence-level claims: tasks, methods, findings, assumptions, limitations
        for sent in split_sentences(text):
            if len(sent) < 18:
                continue
            s_low = sent.lower()

            if (
                any(k in s_low for k in ("we investigate", "we study", "we examine", "this study", "this paper", "objective", "research question", "aim to", "focus on", "we evaluate", "we compare"))
                or "abstract" in sec_low
                or "introduction" in sec_low
            ):
                if any(k in s_low for k in ("investigate", "study", "examine", "objective", "aim", "evaluate", "compare", "question", "problem", "task", "degradation", "removal", "benchmark", "predict")):
                    if len(signals["tasks_and_questions"]) < 8:
                        signals["tasks_and_questions"].append({
                            "text": sent,
                            "source_document_id": doc_id,
                            "paragraph_id": pid,
                            "section": sec,
                            "pdf_page": page,
                            "quote": sent,
                        })

            if (
                any(k in s_low for k in ("we propose", "we introduce", "we synthesize", "prepared via", "synthesized by", "architecture", "algorithm", "framework", "method", "protocol", "catalyst was prepared", "trained with", "fine-tuned", "hydrothermal", "pyrolysis", "sol-gel"))
                or "method" in sec_low
                or "experiment" in sec_low
            ):
                if any(k in s_low for k in ("propose", "introduce", "synthesiz", "prepar", "algorithm", "model", "architecture", "protocol", "hydrothermal", "pyrolysis", "sol-gel", "baseline", "fine-tun", "retrieval", "prompt")):
                    if len(signals["methods"]) < 8:
                        signals["methods"].append({
                            "text": sent,
                            "source_document_id": doc_id,
                            "paragraph_id": pid,
                            "section": sec,
                            "pdf_page": page,
                            "quote": sent,
                        })

            if (
                any(k in s_low for k in ("results show", "we find", "we found", "demonstrate", "achieved", "outperform", "no significant", "failed to", "worse than", "conclude", "observed", "reached", "removal", "accuracy", "f1", "rate constant", "capacity", "improvement", "reduction", "did not improve"))
                or "result" in sec_low
                or "conclusion" in sec_low
                or "finding" in sec_low
            ):
                if re.search(r"\d|outperform|improv|no significant|did not|fail|worse|higher|lower|conclud|demonstrat|achiev", s_low):
                    if len(signals["findings"]) < 10:
                        signals["findings"].append({
                            "text": sent,
                            "direction": classify_direction(sent),
                            "source_document_id": doc_id,
                            "paragraph_id": pid,
                            "section": sec,
                            "pdf_page": page,
                            "quote": sent,
                        })

            if any(k in s_low for k in ("assum", "under the condition", "only under", "only when", "valid when", "boundary condition", "restricted to", "requires that", "provided that", "operating regime", "scope")):
                if len(signals["assumptions"]) < 6:
                    signals["assumptions"].append({
                        "text": sent,
                        "source_document_id": doc_id,
                        "paragraph_id": pid,
                        "section": sec,
                        "pdf_page": page,
                        "quote": sent,
                    })

            if (
                any(k in s_low for k in ("limitation", "limited to", "caveat", "threat to validity", "drawback", "shortcoming", "future work", "cannot generalize", "did not test", "not tested", "synthetic wastewater only", "deionized water only", "small sample", "single seed", "high cost", "leaching", "reusability was not"))
                or "limitation" in sec_low
            ):
                if len(signals["limitations"]) < 6:
                    signals["limitations"].append({
                        "text": sent,
                        "source_document_id": doc_id,
                        "paragraph_id": pid,
                        "section": sec,
                        "pdf_page": page,
                        "quote": sent,
                    })

    return signals


def _parse_leading_float(raw_val):
    m = re.match(r"(\d+(?:\.\d+)?(?:e[+-]?\d+)?)", (raw_val or "").strip(), re.I)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _snippet(text, start, end, pad=55):
    lo = max(0, start - pad)
    hi = min(len(text), end + pad)
    return text[lo:hi].strip()


def deduplicate_documents(docs):
    """Group multi-format or multi-version copies of the same paper into canonical papers."""
    n = len(docs)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    fingerprints = []
    for d in docs:
        full_text = " ".join(p["text"] for p in d["paragraphs"])
        norm = normalize_for_hash(full_text)
        sha = hashlib.sha256(norm.encode("utf-8")).hexdigest() if norm else None
        title = d["metadata"].get("title", "")
        title_toks = set(tokenize_content(title)) if title and title != "[NOT_REPORTED]" else set()
        shingles = word_shingles(full_text, k=5)
        doi = d["metadata"].get("doi")
        fingerprints.append({
            "sha": sha,
            "doi": doi,
            "title_toks": title_toks,
            "shingles": shingles,
            "norm_len": len(norm),
        })

    pair_reasons = {}
    for i in range(n):
        for j in range(i + 1, n):
            fi, fj = fingerprints[i], fingerprints[j]
            reason = None
            if fi["sha"] and fj["sha"] and fi["sha"] == fj["sha"]:
                reason = "exact_content_hash"
            elif fi["doi"] and fj["doi"] and fi["doi"] == fj["doi"]:
                reason = "matching_doi"
            else:
                t_sim = jaccard(fi["title_toks"], fj["title_toks"])
                s_sim = jaccard(fi["shingles"], fj["shingles"])
                if t_sim >= 0.85 and len(fi["title_toks"]) >= 3 and s_sim >= 0.35:
                    reason = f"title_and_text_overlap(title_j={t_sim:.2f},shingle_j={s_sim:.2f})"
                elif s_sim >= 0.65 and min(len(fi["shingles"]), len(fj["shingles"])) >= 10:
                    reason = f"high_text_shingle_overlap(shingle_j={s_sim:.2f})"
            if reason:
                union(i, j)
                pair_reasons[(i, j)] = reason

    groups = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(i)

    # Format preference when selecting primary canonical source
    format_rank = {
        "json_para": 5,
        "jats_xml_para": 4,
        "markdown_section_para": 3,
        "tex_section_para": 3,
        "pdf_page": 2,
        "docx_para": 2,
        "html_para": 1,
        "text_para": 1,
        "table_row": 1,
    }

    canonical_papers = []
    duplicate_groups = []
    doc_to_canonical = {}

    for g_idx, (_, member_idxs) in enumerate(sorted(groups.items(), key=lambda kv: kv[1][0]), start=1):
        canon_id = f"PAPER_{g_idx:02d}"

        def score_member(idx):
            d = docs[idx]
            readable = 1 if d["readability_status"] == "readable" else 0
            explicit = 1 if any(p.get("explicit_id") for p in d["paragraphs"]) else 0
            text_len = sum(len(p["text"]) for p in d["paragraphs"])
            f_rank = format_rank.get(d["locator_scheme"], 0)
            return (readable, explicit, f_rank, text_len)

        primary_idx = max(member_idxs, key=score_member)
        primary_doc = docs[primary_idx]
        member_ids = [docs[idx]["source_document_id"] for idx in member_idxs]

        reasons = []
        for a_pos in range(len(member_idxs)):
            for b_pos in range(a_pos + 1, len(member_idxs)):
                pair = (min(member_idxs[a_pos], member_idxs[b_pos]), max(member_idxs[a_pos], member_idxs[b_pos]))
                if pair in pair_reasons:
                    reasons.append(pair_reasons[pair])

        # Check metric/length discrepancies across duplicate copies of the same paper
        discrepancies = []
        if len(member_idxs) > 1:
            prim_metrics = {
                (m["metric"], m["raw_value"], m["canonical_unit"])
                for m in primary_doc["signals"]["metrics"]
            }
            for idx in member_idxs:
                if idx == primary_idx:
                    continue
                other = docs[idx]
                other_metrics = {
                    (m["metric"], m["raw_value"], m["canonical_unit"])
                    for m in other["signals"]["metrics"]
                }
                only_other = sorted(other_metrics - prim_metrics)
                only_prim = sorted(prim_metrics - other_metrics)
                if only_other or only_prim:
                    discrepancies.append({
                        "compared_doc_id": other["source_document_id"],
                        "primary_only_metrics": [list(x) for x in only_prim[:5]],
                        "duplicate_only_metrics": [list(x) for x in only_other[:5]],
                    })

        for mid in member_ids:
            doc_to_canonical[mid] = canon_id

        canon_rec = {
            "canonical_paper_id": canon_id,
            "primary_document_id": primary_doc["source_document_id"],
            "member_document_ids": member_ids,
            "is_deduplicated_group": len(member_ids) > 1,
            "dedup_reasons": sorted(set(reasons)),
            "version_or_format_discrepancies": discrepancies,
            "title": primary_doc["metadata"]["title"],
            "year": primary_doc["metadata"]["year"],
            "doi": primary_doc["metadata"]["doi"],
            "locator_scheme": primary_doc["locator_scheme"],
            "readability_status": primary_doc["readability_status"],
            "out_of_scope_candidate": False,
            "relevance_score": 1.0,
        }
        canonical_papers.append(canon_rec)

        if len(member_ids) > 1:
            duplicate_groups.append({
                "canonical_paper_id": canon_id,
                "primary_document_id": primary_doc["source_document_id"],
                "member_document_ids": member_ids,
                "dedup_reasons": sorted(set(reasons)),
                "flag": "SAME_PAPER_MULTI_FORMAT_NOT_CORROBORATION",
                "version_or_format_discrepancies": discrepancies,
            })

    return canonical_papers, duplicate_groups, doc_to_canonical


def screen_out_of_scope(canonical_papers, docs_by_id, query_text):
    """Flag potential out-of-scope documents based on lexical overlap with query and peer corpus."""
    if len(canonical_papers) < 2:
        return []

    query_toks = set(tokenize_content(query_text))
    paper_toks = {}
    for cp in canonical_papers:
        doc = docs_by_id[cp["primary_document_id"]]
        txt = doc["metadata"].get("title", "") + " " + " ".join(p["text"] for p in doc["paragraphs"])
        paper_toks[cp["canonical_paper_id"]] = Counter(tokenize_content(txt))

    def cosine(c1, c2):
        if not c1 or not c2:
            return 0.0
        common = set(c1.keys()) & set(c2.keys())
        dot = sum(c1[k] * c2[k] for k in common)
        n1 = math.sqrt(sum(v * v for v in c1.values()))
        n2 = math.sqrt(sum(v * v for v in c2.values()))
        return dot / (n1 * n2) if n1 and n2 else 0.0

    flagged = []
    for cp in canonical_papers:
        cid = cp["canonical_paper_id"]
        c_self = paper_toks[cid]
        peer_sims = [
            cosine(c_self, paper_toks[other["canonical_paper_id"]])
            for other in canonical_papers
            if other["canonical_paper_id"] != cid
        ]
        max_peer = max(peer_sims) if peer_sims else 0.0
        q_overlap = len(set(c_self.keys()) & query_toks) / max(len(query_toks), 1) if query_toks else 0.0
        score = round(max(max_peer, q_overlap), 4)
        cp["relevance_score"] = score
        if max_peer < 0.04 and (not query_toks or q_overlap < 0.04) and sum(c_self.values()) >= 15:
            cp["out_of_scope_candidate"] = True
            flagged.append({
                "canonical_paper_id": cid,
                "primary_document_id": cp["primary_document_id"],
                "max_peer_cosine": round(max_peer, 4),
                "query_overlap": round(q_overlap, 4),
                "marker": "[OUT_OF_SCOPE_CANDIDATE]",
            })
    return flagged


def detect_label_mismatches(docs, manifest_entries):
    """Compare declared manifest/filename labels against actual extracted content."""
    mismatches = []
    for doc in docs:
        doc_id = doc["source_document_id"]
        actual_title = doc["metadata"].get("title", "")
        if not actual_title or actual_title == "[NOT_REPORTED]":
            continue
        actual_toks = set(tokenize_content(actual_title))
        # Check manifest declared title if present
        m_entry = manifest_entries.get(doc_id) or manifest_entries.get(doc["source_file"])
        if m_entry and isinstance(m_entry, dict):
            declared_title = str(m_entry.get("title") or "")
            if declared_title:
                decl_toks = set(tokenize_content(declared_title))
                sim = jaccard(actual_toks, decl_toks)
                if len(decl_toks) >= 3 and len(actual_toks) >= 3 and sim < 0.25:
                    mismatches.append({
                        "source_document_id": doc_id,
                        "source_file": doc["source_file"],
                        "flag": "LABEL_VS_CONTENT_MISMATCH",
                        "declared_label": declared_title,
                        "actual_content_title": actual_title,
                        "token_jaccard": round(sim, 3),
                    })
    return mismatches


def discover_control_file(input_dir, explicit_path, candidates):
    if explicit_path:
        return explicit_path if os.path.isfile(explicit_path) else None
    for name in candidates:
        p = os.path.join(input_dir, name)
        if os.path.isfile(p):
            return p
    return None


def main():
    ap = argparse.ArgumentParser(
        description="Stage 1: Multi-document intake, structural indexing, deduplication, and signal extraction."
    )
    ap.add_argument("--input-dir", default="/input", help="Directory containing case.json, workorder, and corpus files")
    ap.add_argument("--work-dir", default="/app/work", help="Working directory for case_brief.json and corpus_index.json")
    ap.add_argument("--case-json", default=None, help="Optional explicit path to case.json")
    ap.add_argument("--task-md", default=None, help="Optional explicit path to task.md")
    ap.add_argument("--workorder", default=None, help="Optional explicit path to comparison-workorder.json")
    ap.add_argument("--manifest", default=None, help="Optional explicit path to corpus-manifest.json")
    ap.add_argument("--ocr-fallback", action="store_true", help="Attempt pdftoppm+tesseract OCR on empty/garbled PDF pages")
    ap.add_argument("--verbose", action="store_true", help="Print detailed progress")
    args = ap.parse_args()

    input_dir = os.path.abspath(args.input_dir)
    work_dir = os.path.abspath(args.work_dir)
    os.makedirs(work_dir, exist_ok=True)

    case_path = discover_control_file(input_dir, args.case_json, ["case.json"])
    task_path = discover_control_file(input_dir, args.task_md, ["task.md"])
    workorder_path = discover_control_file(
        input_dir,
        args.workorder,
        ["comparison-workorder.json", "comparison_workorder.json", "workorder.json"],
    )
    manifest_path = discover_control_file(
        input_dir,
        args.manifest,
        ["corpus-manifest.json", "corpus_manifest.json", "manifest.json"],
    )

    warnings = []
    case_data = {}
    if case_path:
        case_data, err = read_json_safe(case_path)
        if err:
            warnings.append(f"Failed to parse case.json ({case_path}): {err}")
            case_data = {}
    else:
        warnings.append("No case.json found in input directory")

    task_text = ""
    if task_path:
        with open(task_path, "r", encoding="utf-8", errors="replace") as f:
            task_text = f.read()

    workorder_data = {}
    if workorder_path:
        workorder_data, err = read_json_safe(workorder_path)
        if err:
            warnings.append(f"Failed to parse comparison-workorder.json ({workorder_path}): {err}")
            workorder_data = {}

    manifest_data = {}
    manifest_entries = {}
    if manifest_path:
        manifest_data, err = read_json_safe(manifest_path)
        if err:
            warnings.append(f"Failed to parse corpus-manifest.json ({manifest_path}): {err}")
            manifest_data = {}
        elif isinstance(manifest_data, dict):
            entries = manifest_data.get("documents") or manifest_data.get("papers") or manifest_data.get("files") or []
            if isinstance(entries, list):
                for e in entries:
                    if isinstance(e, dict):
                        if e.get("source_document_id") or e.get("document_id") or e.get("doc_id"):
                            manifest_entries[str(e.get("source_document_id") or e.get("document_id") or e.get("doc_id"))] = e
                        if e.get("path") or e.get("file"):
                            manifest_entries[str(e.get("path") or e.get("file"))] = e
        elif isinstance(manifest_data, list):
            for e in manifest_data:
                if isinstance(e, dict):
                    did = e.get("source_document_id") or e.get("document_id") or e.get("doc_id")
                    if did:
                        manifest_entries[str(did)] = e

    # Discover all candidate corpus files under input_dir
    control_abs = {
        os.path.abspath(p)
        for p in (case_path, task_path, workorder_path, manifest_path)
        if p
    }
    discovered_files = []
    for dirpath, dirnames, filenames in os.walk(input_dir):
        dirnames.sort()
        for fn in sorted(filenames):
            full_p = os.path.abspath(os.path.join(dirpath, fn))
            if full_p in control_abs:
                continue
            if fn.lower() in CONTROL_FILENAMES:
                continue
            ext = os.path.splitext(fn)[1].lower()
            if ext in SUPPORTED_EXTS:
                discovered_files.append(full_p)

    # Reconcile any files explicitly listed in workorder / manifest / case.json
    declared_paths = []
    for container in (manifest_data, workorder_data, case_data):
        if isinstance(container, dict):
            for key in ("documents", "corpus_files", "files", "papers", "materials"):
                val = container.get(key)
                if isinstance(val, list):
                    for item in val:
                        if isinstance(item, str):
                            declared_paths.append(item)
                        elif isinstance(item, dict):
                            p = item.get("path") or item.get("file") or item.get("filename")
                            if isinstance(p, str):
                                declared_paths.append(p)

    missing_declared_files = []
    discovered_abs_set = set(discovered_files)
    for rel in declared_paths:
        cand = rel if os.path.isabs(rel) else os.path.abspath(os.path.join(input_dir, rel))
        if os.path.isfile(cand):
            if cand not in discovered_abs_set and cand not in control_abs:
                discovered_files.append(cand)
                discovered_abs_set.add(cand)
        else:
            missing_declared_files.append(rel)
            warnings.append(f"Declared corpus file missing on disk: {rel}")

    # Parse every discovered corpus document
    docs = []
    used_doc_ids = set()

    # Also support inline documents embedded directly inside comparison-workorder.json or case.json
    for src_name, container in (("comparison-workorder.json", workorder_data), ("case.json", case_data)):
        if isinstance(container, dict):
            inline_docs = container.get("inline_documents")
            if isinstance(inline_docs, list):
                for idx, item in enumerate(inline_docs, start=1):
                    if isinstance(item, dict):
                        parsed = parse_single_json_paper(item, f"inline_{idx:02d}")
                        did = parsed["source_document_id"]
                        if did in used_doc_ids:
                            did = make_doc_id(did, used_doc_ids)
                            parsed["source_document_id"] = did
                        else:
                            used_doc_ids.add(did)
                        parsed["source_file"] = f"{src_name}#inline_{idx:02d}"
                        parsed["metadata"] = extract_metadata_from_paragraphs(
                            parsed["paragraphs"], parsed.pop("raw_metadata", {}), parsed["source_file"]
                        )
                        parsed["signals"] = extract_document_signals(parsed)
                        docs.append(parsed)

    for full_p in discovered_files:
        rel_p = os.path.relpath(full_p, input_dir).replace("\\", "/")
        ext = os.path.splitext(full_p)[1].lower()
        fallback_id = make_doc_id(rel_p, used_doc_ids)

        if ext == ".pdf":
            parsed_list = [parse_pdf_document(full_p, fallback_id, ocr_fallback=args.ocr_fallback)]
        elif ext == ".json":
            # Free fallback_id temporarily so explicit source_document_id inside JSON can claim it cleanly
            used_doc_ids.discard(fallback_id)
            parsed_list = parse_json_file(full_p, fallback_id)
            for p_doc in parsed_list:
                desired = p_doc["source_document_id"]
                if desired in used_doc_ids:
                    p_doc["source_document_id"] = make_doc_id(desired, used_doc_ids)
                else:
                    used_doc_ids.add(desired)
        elif ext in (".xml", ".jats"):
            parsed_list = [parse_xml_jats_document(full_p, fallback_id)]
        elif ext in (".md", ".markdown"):
            parsed_list = [parse_markdown_or_text_document(full_p, fallback_id, is_markdown=True)]
        elif ext == ".txt":
            parsed_list = [parse_markdown_or_text_document(full_p, fallback_id, is_markdown=False)]
        elif ext == ".tex":
            parsed_list = [parse_tex_document(full_p, fallback_id)]
        elif ext == ".docx":
            parsed_list = [parse_docx_document(full_p, fallback_id)]
        elif ext == ".csv":
            parsed_list = [parse_csv_tsv_document(full_p, fallback_id, delimiter=",")]
        elif ext == ".tsv":
            parsed_list = [parse_csv_tsv_document(full_p, fallback_id, delimiter="\t")]
        elif ext in (".html", ".htm"):
            parsed_list = [parse_html_document(full_p, fallback_id)]
        else:
            continue

        for parsed in parsed_list:
            parsed["source_file"] = rel_p
            parsed["file_ext"] = ext
            parsed["metadata"] = extract_metadata_from_paragraphs(
                parsed["paragraphs"], parsed.pop("raw_metadata", {}), rel_p
            )
            parsed["signals"] = extract_document_signals(parsed)
            docs.append(parsed)
            if args.verbose:
                print(
                    f"[intake] {parsed['source_document_id']} ({parsed['locator_scheme']}) "
                    f"paras={len(parsed['paragraphs'])} metrics={len(parsed['signals']['metrics'])} "
                    f"status={parsed['readability_status']}",
                    file=sys.stderr,
                )

    # Deduplicate same-paper multi-format / multi-version documents
    canonical_papers, duplicate_groups, doc_to_canonical = deduplicate_documents(docs)
    for d in docs:
        d["canonical_paper_id"] = doc_to_canonical.get(d["source_document_id"])

    docs_by_id = {d["source_document_id"]: d for d in docs}

    # Out-of-scope screening
    query_parts = [task_text]
    if isinstance(workorder_data, dict):
        for qk in ("research_question", "topic", "objective", "query", "description", "title"):
            if workorder_data.get(qk):
                query_parts.append(str(workorder_data[qk]))
    if isinstance(case_data, dict):
        for qk in ("question", "prompt", "topic", "description", "title"):
            if case_data.get(qk):
                query_parts.append(str(case_data[qk]))
    out_of_scope_candidates = screen_out_of_scope(canonical_papers, docs_by_id, " ".join(query_parts))

    # Label vs content audit
    label_mismatches = detect_label_mismatches(docs, manifest_entries)

    # Single-paper corpus warning (organizer v2 explicitly states single-paper summary != multi-doc comparison)
    if len(canonical_papers) < 2:
        warnings.append(
            f"[SINGLE_PAPER_ONLY] Only {len(canonical_papers)} distinct canonical paper(s) indexed; "
            "multi-document synthesis requires >= 2 independent papers."
        )
    if duplicate_groups:
        warnings.append(
            f"SAME_PAPER_MULTI_FORMAT_NOT_CORROBORATION: {len(duplicate_groups)} multi-format/version duplicate group(s) merged."
        )

    # Readability audit summary
    readability_audit = {
        "readable_docs": [d["source_document_id"] for d in docs if d["readability_status"] == "readable"],
        "partial_unreadable_docs": [
            {
                "source_document_id": d["source_document_id"],
                "unreadable_pages": d.get("unreadable_pages", []),
            }
            for d in docs
            if d["readability_status"] == "partial_unreadable"
        ],
        "unreadable_docs": [
            {
                "source_document_id": d["source_document_id"],
                "errors": d.get("errors", []),
                "marker": "[UNREADABLE]",
            }
            for d in docs
            if d["readability_status"] == "unreadable"
        ],
    }

    # Build case_brief.json
    case_id = str(case_data.get("case_id") or workorder_data.get("case_id") or "UNKNOWN_CASE_ID")
    output_contract = case_data.get("output_contract") or workorder_data.get("output_contract") or {}
    required_contract_keys = extract_contract_keys(output_contract)

    workorder_dimensions = []
    for container in (workorder_data, case_data):
        if isinstance(container, dict):
            for dk in ("comparison_dimensions", "common_fields", "required_fields", "fields"):
                val = container.get(dk)
                if isinstance(val, list):
                    for item in val:
                        if isinstance(item, str):
                            workorder_dimensions.append(item)
                        elif isinstance(item, dict) and (item.get("id") or item.get("name")):
                            workorder_dimensions.append(str(item.get("id") or item.get("name")))

    case_brief = {
        "schema_version": "1.0.0",
        "case_id": case_id,
        "case_json_path": case_path,
        "task_md_path": task_path,
        "workorder_path": workorder_path,
        "manifest_path": manifest_path,
        "output_contract": output_contract,
        "required_contract_keys": required_contract_keys,
        "workorder": workorder_data,
        "workorder_dimensions": list(dict.fromkeys(workorder_dimensions)),
        "task_excerpt": task_text[:1500] if task_text else "",
        "corpus_stats": {
            "total_ingested_documents": len(docs),
            "distinct_canonical_papers": len(canonical_papers),
            "duplicate_groups_count": len(duplicate_groups),
            "missing_declared_files": missing_declared_files,
            "out_of_scope_candidates_count": len(out_of_scope_candidates),
            "unreadable_docs_count": len(readability_audit["unreadable_docs"]),
            "partial_unreadable_docs_count": len(readability_audit["partial_unreadable_docs"]),
        },
        "label_mismatches": label_mismatches,
        "warnings": warnings,
    }

    corpus_index = {
        "schema_version": "1.0.0",
        "case_id": case_id,
        "input_dir": input_dir,
        "corpus_stats": case_brief["corpus_stats"],
        "canonical_papers": canonical_papers,
        "duplicate_groups": duplicate_groups,
        "documents": docs,
        "readability_audit": readability_audit,
        "out_of_scope_candidates": out_of_scope_candidates,
        "label_mismatches": label_mismatches,
        "warnings": warnings,
    }

    brief_out = os.path.join(work_dir, "case_brief.json")
    index_out = os.path.join(work_dir, "corpus_index.json")
    write_json_lf(brief_out, case_brief)
    write_json_lf(index_out, corpus_index)

    print(
        f"[multi_doc_intake] OK | case_id={case_id} | docs={len(docs)} | "
        f"canonical_papers={len(canonical_papers)} | dup_groups={len(duplicate_groups)} | "
        f"out_of_scope={len(out_of_scope_candidates)} | brief={brief_out} | index={index_out}"
    )


if __name__ == "__main__":
    main()
