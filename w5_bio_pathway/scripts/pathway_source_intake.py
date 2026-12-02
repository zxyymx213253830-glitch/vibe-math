#!/usr/bin/env python3
"""Script 1: Multi-format biological pathway source intake, entity/PTM/compartment/polarity
extractor, quantitative table indexer, existing SVG DOM auditor, and renderer/font probe.

Pure Python 3.8+ standard library baseline with graceful optional backend upgrades
(pymupdf / pdfplumber / pypdf / pdftotext / tesseract / matplotlib).
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import os
import re

for _env_k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_env_k, "1")
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


# ---------------------------------------------------------------------------
# Controlled biological lexicons (domain heuristics, NEVER used to fabricate
# entities absent from actual /input/ source files)
# ---------------------------------------------------------------------------

COMPARTMENT_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("extracellular", re.compile(r"\b(extracellular|secreted|paracrine|autocrine|serum|medium|outside\s+the\s+cell|interstitial)\b|胞外|细胞外|分泌", re.I)),
    ("plasma_membrane", re.compile(r"\b(plasma\s+membrane|cell\s+membrane|cell\s+surface|transmembrane|membrane-bound|lipid\s+bilayer|receptor\s+tyrosine\s+kinase|RTK|GPCR)\b|细胞膜|质膜|跨膜|膜受体", re.I)),
    ("mitochondrion", re.compile(r"\b(mitochondri\w*|outer\s+mitochondrial\s+membrane|OMM|IMM|cristae|cytochrome\s+c)\b|线粒体", re.I)),
    ("endoplasmic_reticulum", re.compile(r"\b(endoplasmic\s+reticulum|rough\s+ER|smooth\s+ER|ER\s+lumen|ER\s+stress|unfolded\s+protein\s+response|UPR)\b|内质网", re.I)),
    ("golgi", re.compile(r"\b(Golgi\s+apparatus|Golgi\s+body|trans-Golgi|cis-Golgi|Golgi)\b|高尔基体", re.I)),
    ("lysosome", re.compile(r"\b(lysosom\w*|autolysosom\w*|phagolysosom\w*)\b|溶酶体", re.I)),
    ("endosome", re.compile(r"\b(endosom\w*|early\s+endosome|late\s+endosome|multivesicular\s+body)\b|内体", re.I)),
    ("nucleus", re.compile(r"\b(nucle(?:us|ar|oplasmic)|chromatin|promoter|enhancer|transcription(?:al)?\s+start|DNA\s+binding|nuclear\s+envelope|nuclear\s+import|into\s+the\s+nucleus)\b|细胞核|核内|入核|染色质|启动子", re.I)),
    ("cytoplasm", re.compile(r"\b(cytoplasm\w*|cytosol\w*|intracellular\s+cascade|cytoplasmic\s+domain)\b|胞质|细胞质|胞浆", re.I)),
    ("phenotype", re.compile(r"\b(apoptosis|proliferation|autophagy|cell\s+survival|cell\s+cycle\s+arrest|migration|invasion|metastasis|angiogenesis|senescence|inflammation|ferroptosis|pyroptosis|differentiation|immune\s+evasion|metabolic\s+reprogramming|protein\s+synthesis|glycolysis|cell\s+growth|cell\s+death)\b|凋亡|增殖|自噬|存活|周期阻滞|迁移|侵袭|血管生成|炎症|铁死亡|代谢重编程|蛋白合成", re.I)),
]

PTM_PATTERNS: List[Tuple[str, str, re.Pattern]] = [
    ("-P", "dephosphorylation", re.compile(r"\b(dephosphorylat\w*)\b|去磷酸化", re.I)),
    ("P", "phosphorylation", re.compile(r"\b(phosphorylat\w*|autophosphorylat\w*|phospho-[A-Za-z0-9_-]+|\+P\b|p-[A-Z][A-Za-z0-9]{1,8})\b|磷酸化", re.I)),
    ("Ub", "ubiquitination", re.compile(r"\b(ubiquitinat\w*|polyubiquitin\w*|deubiquitinat\w*|\+Ub\b)\b|泛素化", re.I)),
    ("Ac", "acetylation", re.compile(r"\b(acetylat\w*|deacetylat\w*|\+Ac\b)\b|乙酰化", re.I)),
    ("Me", "methylation", re.compile(r"\b(methylat\w*|demethylat\w*|\+Me\b)\b|甲基化", re.I)),
    ("Clv", "cleavage", re.compile(r"\b(cleav\w*|proteoly\w*|caspase-mediated\s+cleavage)\b|剪切|裂解|蛋白水解", re.I)),
]

RESIDUE_SITE_RE = re.compile(r"\b((?:Ser|Thr|Tyr|Lys|Arg|Cys|His|S|T|Y|K)\d{1,4}(?:/(?:Ser|Thr|Tyr|Lys|S|T|Y|K)?\d{1,4})?)\b")

SPECULATIVE_RE = re.compile(
    r"\b(may|might|could|potentially|putativ\w*|hypothesiz\w*|proposed|speculat\w*|possibl\w*|"
    r"presumed|suggest(?:ed|s)?\s+to|hypothetical|candidate|unclear\s+whether|remains?\s+to\s+be\s+determined)\b|"
    r"可能|推测|假设|假说|疑似|尚待证实",
    re.I,
)
INDIRECT_RE = re.compile(r"\b(indirectly|indirect|multi-step|via\s+intermediate|downstream\s+of)\b|间接", re.I)

POSITIVE_VERB_RE = re.compile(
    r"\b(activates?|activated\s+by|stimulates?|promotes?|induces?|enhances?|triggers?|"
    r"upregulates?|drives?|catalyzes?|converts?|generates?|produces?|increases?|sustains?|stabilizes?)\b|"
    r"激活|促进|诱导|上调|增强|催化|驱动|稳定",
    re.I,
)
NEGATIVE_VERB_RE = re.compile(
    r"\b(inhibits?|inhibited\s+by|represses?|suppresses?|blocks?|antagonizes?|attenuates?|"
    r"downregulates?|degrades?|inactivates?|abrogates?|prevents?|reduces?|dephosphorylates?|sequesters?)\b|"
    r"抑制|阻断|下调|降解|拮抗|失活|减弱|阻止",
    re.I,
)
BINDING_VERB_RE = re.compile(
    r"\b(binds?(?:\s+to)?|interacts?\s+with|associates?\s+with|forms?\s+(?:a\s+)?complex\s+with|"
    r"dimerizes?|heterodimerizes?|recruits?|docks?\s+(?:at|to)|couples?\s+to)\b|"
    r"结合|相互作用|形成复合物|二聚化|募集",
    re.I,
)
TRANSLOCATION_VERB_RE = re.compile(
    r"\b(translocates?(?:\s+(?:to|into|from))?|enters?\s+the\s+nucleus|nuclear\s+(?:translocation|import|export)|"
    r"shuttles?|traffics?|secretes?|is\s+exported\s+from|releases?\s+into)\b|"
    r"易位|入核|出核|核转位|转运|分泌",
    re.I,
)
TRANSCRIPTION_VERB_RE = re.compile(
    r"\b(transcribes?|activates?\s+transcription\s+of|represses?\s+transcription\s+of|"
    r"drives?\s+expression\s+of|binds?\s+(?:the\s+)?promoter\s+of|induces?\s+mRNA\s+expression)\b|"
    r"转录|启动子结合|驱动表达",
    re.I,
)

# Common English/scientific non-entity uppercase stop tokens to avoid noisy false positives
STOP_UPPER: Set[str] = {
    "THE", "AND", "FOR", "WITH", "FROM", "THAT", "THIS", "INTO", "OVER", "UNDER", "AFTER",
    "BEFORE", "BETWEEN", "THROUGH", "DURING", "USING", "BASED", "SHOWN", "TABLE", "FIGURE",
    "FIG", "PANEL", "DATA", "CELL", "CELLS", "PATHWAY", "SIGNAL", "SIGNALING", "PROTEIN",
    "PROTEINS", "GENE", "GENES", "MRNA", "RNA", "DNA", "PDF", "SVG", "PNG", "JSON", "CSV",
    "TSV", "HTML", "XML", "UTF", "DPI", "WCAG", "SBGN", "SBML", "NOTE", "TODO", "NULL",
    "TRUE", "FALSE", "NONE", "CASE", "TASK", "INPUT", "OUTPUT", "WORK", "RESULT", "STATUS",
    "HTTP", "HTTPS", "DOI", "PMID", "PMCID", "URL", "USA", "NIH", "NSF", "WHO", "FDA",
    "SD", "SEM", "IQR", "CI", "OR", "HR", "ANOVA", "PCR", "QPCR", "RT", "WB", "IF", "IHC",
    "ELISA", "FACS", "CHIP", "ATAC", "RNASEQ", "SCRNA", "GEO", "TCGA", "KEGG", "GO", "GSEA",
    "FDR", "FC", "LOG", "MIN", "MAX", "MEAN", "MEDIAN", "STD", "CTRL", "WT", "KO", "KD",
    "OE", "DMSO", "PBS", "BSA", "SDS", "PAGE", "EDTA", "HCL", "NACL", "MGCL", "RPM", "HOURS",
    "MINS", "DAYS", "WEEK", "WEEKS", "MONTH", "YEAR", "FIGURES", "METHODS", "RESULTS",
    "ABSTRACT", "INTRODUCTION", "DISCUSSION", "CONCLUSION", "REFERENCES", "SUPPLEMENTARY",
    "LEFT", "RIGHT", "TOP", "BOTTOM", "HIGH", "LOW", "UP", "DOWN", "PLUS", "MINUS", "VIA",
    "PER", "ALL", "ANY", "NOT", "BUT", "CAN", "MAY", "ARE", "WAS", "WERE", "HAS", "HAD",
    "ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE", "TEN",
}

KNOWN_BIO_LOWER_TOKENS: Set[str] = {
    "p53", "p21", "p16", "p27", "p38", "p65", "p50", "p70s6k", "p85", "p110",
    "mTOR", "mTORC1", "mTORC2", "c-Myc", "c-Fos", "c-Jun", "c-Raf", "c-Met", "c-Kit",
    "b-catenin", "beta-catenin", "β-catenin", "IκBα", "IkBa", "NF-κB", "NF-kB",
    "TGF-β", "TGF-beta", "TNF-α", "TNF-alpha", "IFN-γ", "IFN-gamma", "IL-1β", "IL-6", "IL-10",
    "HIF-1α", "HIF-1a", "GSK3β", "GSK3B", "GSK-3β", "4E-BP1", "4EBP1", "S6K1", "eIF4E",
    "B-Raf", "C-Raf", "A-Raf", "cAMP", "cGMP", "Ca2+", "PIP2", "PIP3", "IP3", "DAG",
    "Rapamycin", "Wortmannin", "LY294002", "Gefitinib", "Erlotinib", "Osimertinib",
    "Trametinib", "Vemurafenib", "Sorafenib", "Imatinib", "Metformin", "Everolimus",
    "Alpelisib", "Bortezomib", "Cisplatin", "Doxorubicin", "Paclitaxel", "Tamoxifen",
    "cytochrome c", "Caspase-3", "Caspase-8", "Caspase-9", "Bax", "Bak", "Bcl-2", "Bcl-xL",
    "Mcl-1", "Bid", "tBid", "Bad", "Bim", "Puma", "Noxa", "Survivin", "Wnt", "Frizzled",
    "Notch", "Hedgehog", "Shh", "Patched", "Smoothened", "Gli1", "Hippo", "YAP", "TAZ",
    "LATS1/2", "MST1/2", "Insulin", "Glucagon", "Glucose", "Lactate", "Pyruvate", "Acetyl-CoA",
    "NADH", "NAD+", "ATP", "ADP", "AMP", "GTP", "GDP", "ROS", "NO", "Ubiquitin",
}

ENTITY_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])("
    r"(?:mTORC[12]|mTOR|p\d{2,3}(?:S6K)?|c-[A-Z][a-z]{2,4}|[A-Z]-[A-Z][a-z]{2,4}|"
    r"NF-[κk]B|I[κk]B[αa]|TGF-[βb]|TNF-[αa]|IFN-[γg]|HIF-1[αa]|GSK-?3[βb]|"
    r"4E-?BP1|eIF4E|β-catenin|beta-catenin|Ca2\+|PIP[23]|cAMP|cGMP|IL-\d+[αβab]?|"
    r"PD-L?1|CTLA-4|VEGF[A-D]?|EGF[R]?|FGF[R]?\d?|IGF-?1R?|HER[2-4]|ERBB[2-4]|"
    r"PI3K|PIK3[A-Z0-9]+|AKT[1-3]?|ERK1/2|MEK1/2|RAF1?|BRAF|KRAS|NRAS|HRAS|RAS|"
    r"TSC1/2|TSC[12]|RHEB|PTEN|AMPK|LKB1|ULK1|FOXO[134]a?|STAT[1-6]|JAK[1-3]|TYK2|"
    r"SMAD[1-7](?:/\d)?|TP53|MDM2|CCND1|CDK[1-9]|CDKN1A|RB1|E2F1|MYC|BCL2|BAX|BAD|"
    r"CASP[389]|Caspase-[389]|NLRP3|ASC|GSDMD|STING|cGAS|TBK1|IRF3|TLR[1-9]|MYD88|"
    r"KEAP1|NRF2|SOD2|GPX4|SLC7A11|ACSL4|LC3B?|ATG\d+|BECN1|SQSTM1|p62|PARP1?|"
    r"BRCA[12]|ATM|ATR|CHK[12]|WEE1|PLK1|AURKA|SRC|FAK|RHOA|RAC1|CDC42|ROCK[12]|"
    r"YAP1?|TAZ|LATS[12]|MST[12]|NOTCH[1-4]|DLL[134]|JAG[12]|SHH|PTCH1|SMO|GLI[12]|"
    r"WNT\d*[A-Z]?|FZD\d*|DVL\d*|APC|AXIN[12]|CTNNB1|LEF1|TCF[1-4]|S6K1?|RPS6|"
    r"GRB2|SOS1?|SHC1?|IRS[12]|PDK1|SGK1|PKA|PKC|PLC[γg]\d?|CAMKII|CREB1?|AP-1|SP1|"
    r"Rapamycin|Everolimus|Alpelisib|Wortmannin|LY294002|Gefitinib|Erlotinib|Osimertinib|"
    r"Trametinib|Vemurafenib|Metformin|Imatinib|Sorafenib|Cisplatin|Doxorubicin)|"
    r"[A-Z][A-Z0-9]{1,7}(?:-[A-Z0-9]{1,4})?(?:/[A-Z0-9]{1,3})?"
    r")(?![A-Za-z0-9_])"
)

ITALIC_GENE_RE = re.compile(
    r"(?:\*([A-Za-z][A-Za-z0-9-]{1,12})\*|<i>([A-Za-z][A-Za-z0-9-]{1,12})</i>|\\textit\{([A-Za-z][A-Za-z0-9-]{1,12})\})"
)

PHENOTYPE_PHRASE_RE = re.compile(
    r"\b(cell\s+proliferation|proliferation|apoptosis|cell\s+death|cell\s+survival|autophagy|"
    r"protein\s+synthesis|cell\s+growth|cell\s+cycle\s+arrest|G1/S\s+transition|migration|invasion|"
    r"metastasis|angiogenesis|senescence|inflammation|ferroptosis|pyroptosis|glycolysis|"
    r"metabolic\s+reprogramming|immune\s+evasion|DNA\s+repair|EMT|epithelial-mesenchymal\s+transition|"
    r"translation\s+initiation|ribosome\s+biogenesis|lipid\s+synthesis|mitophagy)\b",
    re.I,
)


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text_safe(path: Path) -> Tuple[str, Optional[str]]:
    try:
        raw = path.read_bytes()
        for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
            try:
                return raw.decode(enc), None
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace"), "decoded_with_replacement"
    except Exception as exc:
        return "", f"read_error: {exc}"


def check_garbled_text(text: str) -> Dict[str, Any]:
    cid_hits = len(re.findall(r"\(cid:\d+\)", text))
    pua_hits = sum(1 for ch in text if 0xE000 <= ord(ch) <= 0xF8FF)
    repl_hits = text.count("\ufffd")
    return {
        "cid_count": cid_hits,
        "pua_count": pua_hits,
        "replacement_char_count": repl_hits,
        "is_garbled": (cid_hits > 0 or pua_hits > 3 or repl_hits > 5),
    }


def extract_pdf(path: Path) -> Dict[str, Any]:
    """Multi-backend PDF text extractor with page-level locators & OCR fallback."""
    pages: List[Dict[str, Any]] = []
    backend_used = None
    warnings: List[str] = []

    # Backend 1: PyMuPDF (pymupdf or fitz)
    if backend_used is None:
        mod = None
        for mod_name in ("pymupdf", "fitz"):
            if importlib.util.find_spec(mod_name):
                try:
                    mod = __import__(mod_name)
                    break
                except Exception:
                    mod = None
        if mod is not None:
            try:
                doc = mod.open(str(path))
                for idx, page in enumerate(doc, start=1):
                    txt = page.get_text("text") or ""
                    pages.append({"page": idx, "text": txt, "garble": check_garbled_text(txt)})
                doc.close()
                backend_used = "pymupdf"
            except Exception as exc:
                warnings.append(f"pymupdf_failed: {exc}")

    # Backend 2: pdfplumber
    if backend_used is None and importlib.util.find_spec("pdfplumber"):
        try:
            import pdfplumber  # type: ignore

            with pdfplumber.open(str(path)) as pdf:
                for idx, page in enumerate(pdf.pages, start=1):
                    txt = page.extract_text() or ""
                    pages.append({"page": idx, "text": txt, "garble": check_garbled_text(txt)})
            backend_used = "pdfplumber"
        except Exception as exc:
            warnings.append(f"pdfplumber_failed: {exc}")

    # Backend 3: pypdf / PyPDF2
    if backend_used is None:
        for mod_name in ("pypdf", "PyPDF2"):
            if importlib.util.find_spec(mod_name):
                try:
                    mod = __import__(mod_name)
                    reader = mod.PdfReader(str(path))
                    for idx, page in enumerate(reader.pages, start=1):
                        txt = page.extract_text() or ""
                        pages.append({"page": idx, "text": txt, "garble": check_garbled_text(txt)})
                    backend_used = mod_name
                    break
                except Exception as exc:
                    warnings.append(f"{mod_name}_failed: {exc}")

    # Backend 4: pdftotext CLI
    if backend_used is None and shutil.which("pdftotext"):
        try:
            proc = subprocess.run(
                ["pdftotext", "-layout", str(path), "-"],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                raw_pages = proc.stdout.split("\x0c")
                for idx, txt in enumerate(raw_pages, start=1):
                    if txt.strip():
                        pages.append({"page": idx, "text": txt, "garble": check_garbled_text(txt)})
                backend_used = "pdftotext"
        except Exception as exc:
            warnings.append(f"pdftotext_failed: {exc}")

    # OCR fallback if pages are empty/image-only and pdftoppm + tesseract exist
    empty_pages = [p["page"] for p in pages if len(p["text"].strip()) < 25]
    if (not pages or empty_pages) and shutil.which("tesseract") and shutil.which("pdftoppm"):
        try:
            import tempfile

            with tempfile.TemporaryDirectory() as td:
                subprocess.run(
                    ["pdftoppm", "-png", "-r", "200", str(path), os.path.join(td, "page")],
                    capture_output=True,
                    timeout=90,
                )
                pngs = sorted(Path(td).glob("page-*.png"))
                ocr_map: Dict[int, str] = {}
                for img in pngs:
                    m = re.search(r"page-(\d+)\.png$", img.name)
                    pno = int(m.group(1)) if m else 1
                    if pages and pno not in empty_pages:
                        continue
                    pr = subprocess.run(
                        ["tesseract", str(img), "stdout", "--psm", "6"],
                        capture_output=True,
                        text=True,
                        timeout=60,
                    )
                    if pr.returncode == 0 and pr.stdout.strip():
                        ocr_map[pno] = pr.stdout
                if ocr_map:
                    if not pages:
                        for pno in sorted(ocr_map):
                            pages.append({"page": pno, "text": ocr_map[pno], "garble": check_garbled_text(ocr_map[pno]), "ocr": True})
                    else:
                        for p in pages:
                            if p["page"] in ocr_map:
                                p["text"] = ocr_map[p["page"]]
                                p["ocr"] = True
                    backend_used = (backend_used or "ocr") + "+tesseract"
        except Exception as exc:
            warnings.append(f"ocr_fallback_failed: {exc}")

    if backend_used is None:
        warnings.append("[UNREADABLE_SOURCE] No PDF text extraction backend succeeded.")

    return {
        "backend": backend_used or "unavailable",
        "page_count": len(pages),
        "pages": pages,
        "warnings": warnings,
    }


def extract_docx(path: Path) -> List[Dict[str, str]]:
    """Pure-stdlib DOCX paragraph & table extractor."""
    blocks: List[Dict[str, str]] = []
    try:
        with zipfile.ZipFile(str(path), "r") as zf:
            if "word/document.xml" not in zf.namelist():
                return blocks
            root = ET.fromstring(zf.read("word/document.xml"))
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        p_idx = 0
        for p in root.findall(".//w:body/w:p", ns):
            p_idx += 1
            txt = "".join(t.text or "" for t in p.findall(".//w:t", ns)).strip()
            if txt:
                blocks.append({"locator": f"{path.name}:para:{p_idx}", "text": txt})
        t_idx = 0
        for tbl in root.findall(".//w:body/w:tbl", ns):
            t_idx += 1
            for r_idx, row in enumerate(tbl.findall(".//w:tr", ns), start=1):
                cells = [
                    "".join(t.text or "" for t in c.findall(".//w:t", ns)).strip()
                    for c in row.findall(".//w:tc", ns)
                ]
                line = " | ".join(c for c in cells if c)
                if line:
                    blocks.append({"locator": f"{path.name}:table:{t_idx}:row:{r_idx}", "text": line})
    except Exception as exc:
        blocks.append({"locator": f"{path.name}:error", "text": f"[UNREADABLE_SOURCE] docx parse error: {exc}"})
    return blocks


def extract_xml_jats(path: Path) -> List[Dict[str, str]]:
    """Extract readable sections/captions from XML / PMC JATS XML."""
    blocks: List[Dict[str, str]] = []
    try:
        tree = ET.parse(str(path))
        root = tree.getroot()
        idx = 0
        for elem in root.iter():
            tag = elem.tag.split("}")[-1].lower()
            if tag in ("title", "p", "caption", "label", "abstract", "article-title"):
                txt = " ".join("".join(elem.itertext()).split())
                if len(txt) >= 8:
                    idx += 1
                    blocks.append({"locator": f"{path.name}:{tag}:{idx}", "text": txt})
    except Exception as exc:
        txt, err = read_text_safe(path)
        if txt:
            for i, line in enumerate(txt.splitlines(), start=1):
                if line.strip():
                    blocks.append({"locator": f"{path.name}:L{i}", "text": line.strip()})
        else:
            blocks.append({"locator": f"{path.name}:error", "text": f"[UNREADABLE_SOURCE] xml error: {exc} ({err})"})
    return blocks


def inspect_existing_svg(path: Path) -> Dict[str, Any]:
    """Inventory an existing SVG file for source-preserving editing and pre-audit."""
    info: Dict[str, Any] = {
        "file": str(path),
        "name": path.name,
        "valid_xml": False,
        "viewBox": None,
        "width": None,
        "height": None,
        "markers": [],
        "has_tbar_marker": False,
        "layers": [],
        "texts": [],
        "edges": [],
        "warnings": [],
    }
    try:
        tree = ET.parse(str(path))
        root = tree.getroot()
        info["valid_xml"] = True
        info["viewBox"] = root.attrib.get("viewBox")
        info["width"] = root.attrib.get("width")
        info["height"] = root.attrib.get("height")
        for elem in root.iter():
            tag = elem.tag.split("}")[-1]
            eid = elem.attrib.get("id", "")
            if tag == "marker":
                info["markers"].append(eid)
                low = eid.lower()
                inner_xml = ET.tostring(elem, encoding="unicode")
                if "tbar" in low or "inhibit" in low or "blunt" in low or "<line" in inner_xml:
                    info["has_tbar_marker"] = True
            elif tag == "g" and eid:
                info["layers"].append({
                    "id": eid,
                    "transform": elem.attrib.get("transform", ""),
                    "data_attrs": {k: v for k, v in elem.attrib.items() if k.startswith("data-")},
                })
            elif tag == "text":
                txt = " ".join("".join(elem.itertext()).split())
                if txt:
                    info["texts"].append({
                        "id": eid,
                        "text": txt,
                        "x": elem.attrib.get("x"),
                        "y": elem.attrib.get("y"),
                        "font_size": elem.attrib.get("font-size"),
                        "fill": elem.attrib.get("fill"),
                    })
            elif tag in ("path", "line", "polyline"):
                m_end = elem.attrib.get("marker-end", "")
                m_start = elem.attrib.get("marker-start", "")
                dash = elem.attrib.get("stroke-dasharray", "")
                if m_end or m_start or elem.attrib.get("data-edge-id"):
                    info["edges"].append({
                        "id": eid,
                        "tag": tag,
                        "stroke": elem.attrib.get("stroke", ""),
                        "stroke_dasharray": dash,
                        "marker_start": m_start,
                        "marker_end": m_end,
                        "data_type": elem.attrib.get("data-type", ""),
                        "data_polarity": elem.attrib.get("data-polarity", ""),
                    })
        if not info["has_tbar_marker"]:
            info["warnings"].append("Existing SVG lacks a detectable T-bar inhibition <marker> in <defs>.")
        if not info["viewBox"]:
            info["warnings"].append("Existing SVG lacks explicit viewBox attribute.")
    except Exception as exc:
        info["warnings"].append(f"SVG XML parse failure: {exc}")
    return info


def parse_tabular_data(path: Path) -> Dict[str, Any]:
    """Parse CSV/TSV quantitative source tables with exact row locators."""
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    text, err = read_text_safe(path)
    if err and not text:
        return {"file": path.name, "error": err, "columns": [], "rows": []}
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return {"file": path.name, "columns": [], "rows": []}
    if delimiter == "," and "\t" in lines[0] and lines[0].count("\t") > lines[0].count(","):
        delimiter = "\t"
    reader = csv.DictReader(lines, delimiter=delimiter)
    cols = [c.strip() for c in (reader.fieldnames or []) if c is not None]
    entity_col = None
    for c in cols:
        if re.search(r"^(gene|protein|symbol|entity|molecule|node|name|target|id|feature)", c, re.I):
            entity_col = c
            break
    if entity_col is None and cols:
        entity_col = cols[0]

    quant_cols = [
        c for c in cols
        if c != entity_col and re.search(
            r"(log2?fc|fold|fc|pval|p_val|p-val|padj|fdr|qval|expr|tpm|fpkm|cpm|zscore|score|conf|weight|activity|phospho|ratio|time|t\d)",
            c,
            re.I,
        )
    ]

    records: List[Dict[str, Any]] = []
    for r_idx, row in enumerate(reader, start=2):
        clean_row: Dict[str, Any] = {}
        numeric_fields: Dict[str, float] = {}
        for k, v in row.items():
            if k is None:
                continue
            ks = k.strip()
            vs = (v or "").strip()
            clean_row[ks] = vs
            try:
                num = float(vs)
                numeric_fields[ks] = num
            except ValueError:
                pass
        ent = clean_row.get(entity_col, "") if entity_col else ""
        records.append({
            "locator": f"{path.name}:row:{r_idx}",
            "entity": ent,
            "values": clean_row,
            "numeric": numeric_fields,
        })
    return {
        "file": path.name,
        "columns": cols,
        "entity_column": entity_col,
        "quantitative_columns": quant_cols,
        "row_count": len(records),
        "rows": records,
    }


def split_sentences(text: str) -> List[str]:
    """Split text into clean mechanism-bearing sentences (English + Chinese)."""
    # Protect decimal numbers and abbreviations like Fig. 3
    protected = re.sub(r"\b(Fig|Eq|Ref|et al|vs|Dr|Mr|Ms)\.", r"\1<DOT>", text)
    protected = re.sub(r"(\d)\.(\d)", r"\1<DEC>\2", protected)
    raw = re.split(r"(?:(?<=[\.\!\?\;\。\！\？\；])\s+|\n+)", protected)
    out: List[str] = []
    for seg in raw:
        s = seg.replace("<DOT>", ".").replace("<DEC>", ".").strip()
        if len(s) >= 8:
            out.append(s)
    return out


def infer_entity_kind(symbol: str, context: str) -> str:
    ctx = context.lower()
    sym_low = symbol.lower()
    if re.search(r"\b(receptor|rtk|gpcr|transmembrane\s+receptor|surface\s+receptor)\b|受体", ctx) and (
        sym_low.endswith("r") or sym_low in ("egfr", "her2", "erbb2", "igf1r", "vegfr2", "pd-1", "tlr4", "frizzled", "notch1")
        or re.search(rf"{re.escape(sym_low)}\s+(?:receptor|rtk)", ctx)
    ):
        return "receptor"
    if re.search(rf"\b(ligand|growth\s+factor|cytokine|chemokine|hormone)\b[^.;]{{0,35}}\b{re.escape(sym_low)}\b|\b{re.escape(sym_low)}\b[^.;]{{0,25}}\b(ligand|binds\s+to\s+the\s+receptor|cytokine)\b", ctx):
        return "ligand"
    if re.search(rf"\b(inhibitor|drug|compound|antagonist|small\s+molecule)\b[^.;]{{0,30}}\b{re.escape(sym_low)}\b", ctx) or sym_low in (
        "rapamycin", "everolimus", "wortmannin", "ly294002", "gefitinib", "erlotinib", "osimertinib", "trametinib", "vemurafenib", "metformin", "alpelisib", "imatinib", "cisplatin", "doxorubicin"
    ):
        return "drug"
    if re.search(rf"\b(complex|heterodimer|homodimer)\b[^.;]{{0,30}}\b{re.escape(sym_low)}\b|\b{re.escape(sym_low)}\b[^.;]{{0,20}}\b(complex|dimer)\b", ctx) or sym_low in ("mtorc1", "mtorc2", "tsc1/2", "nf-kb", "nf-κb", "ap-1"):
        return "protein_complex"
    if re.search(rf"\b(transcription\s+factor|tf|transactivator|transcriptional\s+repressor)\b[^.;]{{0,30}}\b{re.escape(sym_low)}\b|\b{re.escape(sym_low)}\b[^.;]{{0,25}}\b(transcription\s+factor|binds\s+the\s+promoter|transcribes)\b", ctx):
        return "transcription_factor"
    if re.search(rf"\b(target\s+gene|gene|promoter|locus)\b[^.;]{{0,25}}\b{re.escape(sym_low)}\b|\b{re.escape(sym_low)}\b[^.;]{{0,20}}\b(gene|promoter|transcription)\b", ctx):
        return "gene"
    if re.search(rf"\b{re.escape(sym_low)}\s+mRNA\b|\bmRNA\s+(?:of\s+)?{re.escape(sym_low)}\b", ctx):
        return "mrna"
    if re.search(rf"\b(kinase|phosphatase|enzyme|lipase|synthase|protease|ligase)\b[^.;]{{0,30}}\b{re.escape(sym_low)}\b|\b{re.escape(sym_low)}\b[^.;]{{0,20}}\b(kinase|phosphorylates|catalyzes)\b", ctx):
        return "kinase"
    if sym_low in ("pip2", "pip3", "atp", "adp", "amp", "gtp", "gdp", "camp", "cgmp", "ca2+", "ros", "glucose", "lactate", "pyruvate", "acetyl-coa", "ip3", "dag"):
        return "metabolite"
    return "protein"


def extract_entities_from_sentence(sentence: str) -> Tuple[List[str], Set[str], List[str]]:
    """Return ordered entity mentions, italic gene symbols, and phenotype phrases."""
    italic_genes: Set[str] = set()
    for m in ITALIC_GENE_RE.finditer(sentence):
        sym = m.group(1) or m.group(2) or m.group(3)
        if sym and sym.upper() not in STOP_UPPER and len(sym) >= 2:
            italic_genes.add(sym)

    found: List[Tuple[int, str]] = []
    seen_pos: Set[int] = set()
    for m in ENTITY_TOKEN_RE.finditer(sentence):
        tok = m.group(1)
        if not tok or len(tok) < 2:
            continue
        if tok.upper() in STOP_UPPER:
            continue
        # Reject pure numbers or single-letter-plus-digits table refs like S1, P2, T3 unless known bio
        if re.match(r"^[A-Z]\d{1,2}$", tok) and tok not in ("S6", "G1", "G2", "M1", "M2"):
            continue
        if re.match(r"^\d", tok) and tok not in ("4E-BP1", "4EBP1"):
            continue
        if m.start() not in seen_pos:
            seen_pos.add(m.start())
            found.append((m.start(), tok))

    phenotypes: List[str] = []
    for pm in PHENOTYPE_PHRASE_RE.finditer(sentence):
        ph = " ".join(pm.group(1).split())
        if ph.lower() not in [p.lower() for p in phenotypes]:
            phenotypes.append(ph)

    found.sort(key=lambda x: x[0])
    ordered: List[str] = []
    for _, tok in found:
        if tok not in ordered:
            ordered.append(tok)
    for g in sorted(italic_genes):
        if g not in ordered:
            ordered.append(g)
    return ordered, italic_genes, phenotypes


def extract_interaction_cues(
    sentence: str,
    locator: str,
    entities: List[str],
    phenotypes: List[str],
) -> List[Dict[str, Any]]:
    """Extract candidate directed interactions with polarity, PTM, and evidence qualifiers."""
    cues: List[Dict[str, Any]] = []
    targets_pool = entities + phenotypes
    if len(targets_pool) < 2:
        return cues

    is_speculative = bool(SPECULATIVE_RE.search(sentence))
    is_indirect = bool(INDIRECT_RE.search(sentence))
    evidence = "hypothesized" if is_speculative else ("indirect" if is_indirect else "direct")

    # Detect passive voice ("B is inhibited by A" / "B is phosphorylated by A")
    passive_neg = re.search(r"\b(?:is|are|was|were)\s+(?:directly\s+)?(?:inhibited|repressed|suppressed|blocked|degraded|inactivated|dephosphorylated)\s+by\b", sentence, re.I)
    passive_pos = re.search(r"\b(?:is|are|was|were)\s+(?:directly\s+)?(?:activated|stimulated|promoted|induced|phosphorylated|catalyzed|upregulated|transcribed)\s+by\b", sentence, re.I)

    has_neg = bool(NEGATIVE_VERB_RE.search(sentence))
    has_pos = bool(POSITIVE_VERB_RE.search(sentence))
    has_bind = bool(BINDING_VERB_RE.search(sentence))
    has_transloc = bool(TRANSLOCATION_VERB_RE.search(sentence))
    has_transcr = bool(TRANSCRIPTION_VERB_RE.search(sentence))
    has_phospho = bool(PTM_PATTERNS[1][2].search(sentence))

    if not (has_neg or has_pos or has_bind or has_transloc or has_transcr or has_phospho):
        return cues

    # Find positions of entities/phenotypes in sentence
    mentions: List[Tuple[int, str]] = []
    for item in targets_pool:
        m = re.search(rf"(?<![A-Za-z0-9_]){re.escape(item)}(?![A-Za-z0-9_])", sentence, re.I)
        if m:
            mentions.append((m.start(), item))
    mentions.sort(key=lambda x: x[0])
    if len(mentions) < 2:
        return cues

    # Check consecutive/clause pairs anchored around interaction verbs
    verb_regexes = [
        ("neg", NEGATIVE_VERB_RE),
        ("transcr", TRANSCRIPTION_VERB_RE),
        ("transloc", TRANSLOCATION_VERB_RE),
        ("bind", BINDING_VERB_RE),
        ("pos", POSITIVE_VERB_RE),
        ("phospho", PTM_PATTERNS[1][2]),
    ]

    emitted_pairs: Set[Tuple[str, str, str]] = set()
    for v_kind, v_re in verb_regexes:
        for vm in v_re.finditer(sentence):
            v_pos = vm.start()
            # Closest mention before verb and closest mention after verb
            before = [m for m in mentions if m[0] < v_pos]
            after = [m for m in mentions if m[0] > vm.end() - 1]
            if not before or not after:
                continue
            src = before[-1][1]
            tgt = after[0][1]
            if src.lower() == tgt.lower():
                continue

            # Flip if passive "X is inhibited/activated by Y" right around this verb
            span_ctx = sentence[max(0, v_pos - 22): min(len(sentence), vm.end() + 18)]
            if re.search(r"\b(?:is|are|was|were)\b.*\bby\b", span_ctx, re.I) or (passive_neg and v_kind == "neg") or (passive_pos and v_kind == "pos"):
                if re.search(r"\bby\b", sentence[vm.end(): min(len(sentence), vm.end() + 12)], re.I):
                    src, tgt = tgt, src

            # Determine canonical type & polarity
            clause = sentence[max(0, before[-1][0]): min(len(sentence), after[0][0] + len(after[0][1]) + 25)]
            clause_neg = bool(NEGATIVE_VERB_RE.search(clause))
            clause_spec = bool(SPECULATIVE_RE.search(clause)) or is_speculative
            clause_ind = bool(INDIRECT_RE.search(clause)) or is_indirect
            ev = "hypothesized" if clause_spec else ("indirect" if clause_ind else "direct")

            if v_kind == "neg" or (v_kind == "phospho" and clause_neg):
                polarity = "negative"
                itype = "hypothesized_inhibition" if ev == "hypothesized" else ("indirect_inhibition" if ev == "indirect" else "inhibition")
            elif v_kind == "transcr":
                if clause_neg:
                    polarity = "negative"
                    itype = "hypothesized_inhibition" if ev == "hypothesized" else "repression"
                else:
                    polarity = "positive"
                    itype = "hypothesized_activation" if ev == "hypothesized" else "transcription"
            elif v_kind == "transloc":
                polarity = "neutral"
                itype = "translocation"
            elif v_kind == "bind":
                polarity = "neutral"
                itype = "binding"
            elif v_kind == "phospho":
                polarity = "positive"
                itype = "hypothesized_activation" if ev == "hypothesized" else "phosphorylation"
            else:
                polarity = "positive"
                itype = "hypothesized_activation" if ev == "hypothesized" else ("indirect_activation" if ev == "indirect" else "activation")

            key = (src.lower(), tgt.lower(), polarity)
            if key in emitted_pairs:
                continue
            emitted_pairs.add(key)

            residues = RESIDUE_SITE_RE.findall(clause)
            ptms_found: List[str] = []
            for code, _, pre in PTM_PATTERNS:
                if pre.search(clause):
                    ptms_found.append(code)

            cues.append({
                "source": src,
                "target": tgt,
                "verb": vm.group(0),
                "inferred_type": itype,
                "inferred_polarity": polarity,
                "evidence_strength": ev,
                "ptms": ptms_found,
                "residue_sites": residues,
                "locator": locator,
                "quote": sentence[:260],
            })
    return cues


def probe_environment() -> Dict[str, Any]:
    """Probe available SVG->PNG/PDF renderers, PDF tools, OCR tools, and system fonts."""
    cli_tools = {}
    for tool in ("rsvg-convert", "inkscape", "chromium", "google-chrome", "chromium-browser", "pdftotext", "pdftoppm", "tesseract", "fc-list"):
        cli_tools[tool] = shutil.which(tool) is not None

    py_mods = {}
    for mod in ("cairosvg", "matplotlib", "PIL", "pymupdf", "fitz", "pdfplumber", "pypdf", "reportlab", "lxml", "playwright"):
        py_mods[mod] = importlib.util.find_spec(mod) is not None

    recommended_renderer = "none"
    if cli_tools["rsvg-convert"]:
        recommended_renderer = "rsvg-convert"
    elif cli_tools["inkscape"]:
        recommended_renderer = "inkscape"
    elif py_mods["cairosvg"]:
        recommended_renderer = "cairosvg"
    elif py_mods["matplotlib"]:
        recommended_renderer = "matplotlib_svg_dom"
    elif py_mods["PIL"]:
        recommended_renderer = "pillow_svg_dom"

    fonts_info: Dict[str, Any] = {"latin_sans": [], "cjk_sans": [], "probe_method": "none"}
    if cli_tools["fc-list"]:
        try:
            proc = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True, timeout=15)
            if proc.returncode == 0:
                fams = sorted({ln.strip() for ln in proc.stdout.splitlines() if ln.strip()})
                fonts_info["probe_method"] = "fc-list"
                fonts_info["latin_sans"] = [f for f in fams if re.search(r"^(Arial|Helvetica|DejaVu Sans|Liberation Sans|Noto Sans|Carlito|Inter)", f, re.I)][:10]
                fonts_info["cjk_sans"] = [f for f in fams if re.search(r"(Noto Sans CJK|Source Han|WenQuanYi|YaHei|SimHei|PingFang|Heiti)", f, re.I)][:10]
        except Exception:
            pass
    elif py_mods["matplotlib"]:
        try:
            from matplotlib import font_manager  # type: ignore

            fams = sorted({f.name for f in font_manager.fontManager.ttflist})
            fonts_info["probe_method"] = "matplotlib.font_manager"
            fonts_info["latin_sans"] = [f for f in fams if re.search(r"^(Arial|Helvetica|DejaVu Sans|Liberation Sans|Noto Sans|Calibri|Segoe UI)", f, re.I)][:10]
            fonts_info["cjk_sans"] = [f for f in fams if re.search(r"(Microsoft YaHei|SimHei|Noto Sans CJK|Source Han|WenQuanYi|DengXian|PingFang)", f, re.I)][:10]
        except Exception:
            pass

    return {
        "python_version": sys.version.split()[0],
        "cli_tools": cli_tools,
        "python_modules": py_mods,
        "recommended_renderer": recommended_renderer,
        "fonts": fonts_info,
    }


def run_intake(input_dir: Path, out_index: Path, out_brief: Optional[Path]) -> Dict[str, Any]:
    case_json_path = input_dir / "case.json"
    task_md_path = input_dir / "task.md"

    case_data: Dict[str, Any] = {}
    if case_json_path.is_file():
        txt, _ = read_text_safe(case_json_path)
        try:
            case_data = json.loads(txt)
        except Exception as exc:
            case_data = {"_parse_error": str(exc)}

    task_md_text = ""
    if task_md_path.is_file():
        task_md_text, _ = read_text_safe(task_md_path)

    all_files = sorted(p for p in input_dir.rglob("*") if p.is_file())
    source_files_meta: List[Dict[str, Any]] = []
    text_blocks: List[Dict[str, str]] = []
    tables: List[Dict[str, Any]] = []
    existing_svgs: List[Dict[str, Any]] = []
    warnings: List[str] = []

    for fp in all_files:
        rel = fp.relative_to(input_dir).as_posix()
        ext = fp.suffix.lower()
        meta: Dict[str, Any] = {"rel_path": rel, "size_bytes": fp.stat().st_size, "ext": ext}

        if ext == ".pdf":
            pdf_res = extract_pdf(fp)
            meta["pdf_backend"] = pdf_res["backend"]
            meta["page_count"] = pdf_res["page_count"]
            warnings.extend(f"{rel}: {w}" for w in pdf_res["warnings"])
            for p in pdf_res["pages"]:
                if p["garble"]["is_garbled"]:
                    warnings.append(f"{rel}:p{p['page']}: [UNREADABLE_SOURCE] garbled CID/PUA glyphs detected")
                for s_idx, sent in enumerate(split_sentences(p["text"]), start=1):
                    text_blocks.append({"locator": f"{rel}:p{p['page']}:s{s_idx}", "file": rel, "text": sent})
        elif ext in (".md", ".txt", ".tex", ".rst"):
            txt, err = read_text_safe(fp)
            if err:
                warnings.append(f"{rel}: {err}")
            for ln_no, line in enumerate(txt.splitlines(), start=1):
                clean = line.strip()
                if len(clean) >= 4:
                    text_blocks.append({"locator": f"{rel}:L{ln_no}", "file": rel, "text": clean})
        elif ext in (".xml", ".nxml"):
            blocks = extract_xml_jats(fp)
            for b in blocks:
                text_blocks.append({"locator": b["locator"], "file": rel, "text": b["text"]})
        elif ext == ".docx":
            blocks = extract_docx(fp)
            for b in blocks:
                text_blocks.append({"locator": b["locator"], "file": rel, "text": b["text"]})
        elif ext in (".csv", ".tsv"):
            tbl = parse_tabular_data(fp)
            tbl["rel_path"] = rel
            tables.append(tbl)
            meta["row_count"] = tbl.get("row_count", 0)
            meta["columns"] = tbl.get("columns", [])
        elif ext == ".json":
            txt, err = read_text_safe(fp)
            if err:
                warnings.append(f"{rel}: {err}")
            try:
                jobj = json.loads(txt)
                meta["json_top_keys"] = list(jobj.keys()) if isinstance(jobj, dict) else f"list[{len(jobj)}]"
                # Also index textual strings inside non-case JSON files (e.g. supplementary metadata)
                if rel != "case.json":
                    flat = json.dumps(jobj, ensure_ascii=False)
                    for s_idx, sent in enumerate(split_sentences(flat), start=1):
                        text_blocks.append({"locator": f"{rel}:json:{s_idx}", "file": rel, "text": sent})
            except Exception as exc:
                warnings.append(f"{rel}: json_parse_error: {exc}")
        elif ext == ".svg":
            svg_info = inspect_existing_svg(fp)
            svg_info["rel_path"] = rel
            existing_svgs.append(svg_info)
            warnings.extend(f"{rel}: {w}" for w in svg_info["warnings"])
            for t in svg_info["texts"]:
                text_blocks.append({"locator": f"{rel}:svg_text:{t['id'] or 'anon'}", "file": rel, "text": t["text"]})
        else:
            meta["note"] = "non-text/binary or auxiliary asset"

        source_files_meta.append(meta)

    # Aggregate biological entities, compartments, PTMs, and interactions
    entity_map: Dict[str, Dict[str, Any]] = {}
    interaction_cues: List[Dict[str, Any]] = []
    compartment_evidence: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    ptm_evidence: List[Dict[str, Any]] = []
    has_cjk = False

    def register_entity(symbol: str, kind: str, locator: str, compartment: Optional[str] = None, is_italic_gene: bool = False) -> None:
        key = symbol.strip()
        if not key:
            return
        low = key.lower()
        # Group by exact canonical key unless only case differs (keep gene vs protein distinction!)
        existing = entity_map.get(key)
        if existing is None:
            entity_map[key] = {
                "symbol": key,
                "canonical_lower": low,
                "inferred_kind": "gene" if is_italic_gene else kind,
                "kinds_seen": sorted({kind, "gene"} if is_italic_gene else {kind}),
                "compartments_seen": [compartment] if compartment else [],
                "ptms_seen": [],
                "residue_sites": [],
                "locators": [locator],
                "mention_count": 1,
                "italic_gene_mention": is_italic_gene,
                "ambiguous_gene_protein": False,
                "quantitative_data": [],
            }
        else:
            existing["mention_count"] += 1
            if locator not in existing["locators"] and len(existing["locators"]) < 25:
                existing["locators"].append(locator)
            if kind not in existing["kinds_seen"]:
                existing["kinds_seen"].append(kind)
            if is_italic_gene:
                existing["italic_gene_mention"] = True
                if "gene" not in existing["kinds_seen"]:
                    existing["kinds_seen"].append("gene")
            if compartment and compartment not in existing["compartments_seen"]:
                existing["compartments_seen"].append(compartment)
            # Upgrade generic "protein" to more specific inferred kind
            if existing["inferred_kind"] == "protein" and kind != "protein":
                existing["inferred_kind"] = kind

    for blk in text_blocks:
        txt = blk["text"]
        loc = blk["locator"]
        if re.search(r"[\u4e00-\u9fff]", txt):
            has_cjk = True

        # Compartments mentioned in this sentence
        comps_here: List[str] = []
        for comp_name, cre in COMPARTMENT_PATTERNS:
            if cre.search(txt):
                comps_here.append(comp_name)
                if len(compartment_evidence[comp_name]) < 20:
                    compartment_evidence[comp_name].append({"locator": loc, "quote": txt[:200]})

        primary_comp = next((c for c in comps_here if c != "phenotype"), comps_here[0] if comps_here else None)

        ents, italic_genes, phenos = extract_entities_from_sentence(txt)
        ptms_here: List[Tuple[str, str]] = []
        for code, pname, pre in PTM_PATTERNS:
            if pre.search(txt):
                ptms_here.append((code, pname))
        residues_here = RESIDUE_SITE_RE.findall(txt)

        for sym in ents:
            kind = infer_entity_kind(sym, txt)
            register_entity(sym, kind, loc, compartment=primary_comp, is_italic_gene=(sym in italic_genes))
            for code, _ in ptms_here:
                if code not in entity_map[sym]["ptms_seen"]:
                    entity_map[sym]["ptms_seen"].append(code)
            for res in residues_here:
                if res not in entity_map[sym]["residue_sites"]:
                    entity_map[sym]["residue_sites"].append(res)

        for ph in phenos:
            register_entity(ph, "phenotype", loc, compartment="phenotype")

        if ptms_here and ents:
            ptm_evidence.append({
                "locator": loc,
                "ptms": [c for c, _ in ptms_here],
                "residues": residues_here,
                "entities": ents[:8],
                "quote": txt[:220],
            })

        # Interactions
        cues = extract_interaction_cues(txt, loc, ents, phenos)
        interaction_cues.extend(cues)

    # Link tabular quantitative data to entities
    for tbl in tables:
        for row in tbl.get("rows", []):
            ent = row.get("entity", "").strip()
            if not ent:
                continue
            register_entity(ent, "protein", row["locator"])
            entity_map[ent]["quantitative_data"].append({
                "file": tbl["rel_path"],
                "locator": row["locator"],
                "numeric": row["numeric"],
                "values": row["values"],
            })

    # Flag gene-vs-protein ambiguity
    by_lower: Dict[str, List[str]] = defaultdict(list)
    for sym, info in entity_map.items():
        by_lower[info["canonical_lower"]].append(sym)
        if info["italic_gene_mention"] and any(k in info["kinds_seen"] for k in ("protein", "kinase", "receptor", "transcription_factor")):
            info["ambiguous_gene_protein"] = True

    # Detect polarity conflicts across extracted interaction cues
    pair_polarities: Dict[Tuple[str, str], Set[str]] = defaultdict(set)
    for cue in interaction_cues:
        if cue["inferred_polarity"] in ("positive", "negative"):
            pair_polarities[(cue["source"].lower(), cue["target"].lower())].add(cue["inferred_polarity"])
    polarity_conflicts = [
        {"source": s, "target": t, "polarities": sorted(ps), "tag": "[POLARITY_CONFLICT_IN_SOURCE]"}
        for (s, t), ps in pair_polarities.items()
        if len(ps) > 1
    ]

    env_probe = probe_environment()

    # Build source index
    entities_sorted = sorted(entity_map.values(), key=lambda x: (-x["mention_count"], x["symbol"]))
    index = {
        "schema_version": "1.0.0",
        "generated_at": now_iso(),
        "input_dir": str(input_dir),
        "case_id": case_data.get("case_id", "[NOT_REPORTED]"),
        "output_contract": case_data.get("output_contract", {}),
        "case_metadata": {k: v for k, v in case_data.items() if k not in ("output_contract",)},
        "has_cjk_content": has_cjk,
        "environment": env_probe,
        "source_files": source_files_meta,
        "existing_svgs": existing_svgs,
        "quantitative_tables": tables,
        "entities": entities_sorted,
        "interaction_cues": interaction_cues,
        "compartment_evidence": dict(compartment_evidence),
        "ptm_evidence": ptm_evidence,
        "polarity_conflicts": polarity_conflicts,
        "text_blocks_count": len(text_blocks),
        "text_blocks": text_blocks,
        "warnings": warnings,
    }

    out_index.parent.mkdir(parents=True, exist_ok=True)
    out_index.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Build concise case brief for rapid agent orientation
    mode = "edit_existing_svg" if existing_svgs else "generate_pathway_from_sources"
    brief = {
        "case_id": index["case_id"],
        "detected_mode": mode,
        "output_contract": index["output_contract"],
        "task_md_excerpt": task_md_text[:1800],
        "source_file_count": len(source_files_meta),
        "source_files": [f["rel_path"] for f in source_files_meta],
        "existing_svg_files": [s["rel_path"] for s in existing_svgs],
        "quantitative_table_files": [t["rel_path"] for t in tables],
        "top_entities": [
            {
                "symbol": e["symbol"],
                "inferred_kind": e["inferred_kind"],
                "compartments": e["compartments_seen"],
                "ptms": e["ptms_seen"],
                "mentions": e["mention_count"],
                "has_quant_data": bool(e["quantitative_data"]),
                "ambiguous_gene_protein": e["ambiguous_gene_protein"],
            }
            for e in entities_sorted[:40]
        ],
        "interaction_cue_count": len(interaction_cues),
        "interaction_cues_preview": interaction_cues[:25],
        "polarity_conflicts": polarity_conflicts,
        "has_cjk_content": has_cjk,
        "recommended_renderer": env_probe["recommended_renderer"],
        "fonts": env_probe["fonts"],
        "warnings": warnings,
    }
    if out_brief is not None:
        out_brief.parent.mkdir(parents=True, exist_ok=True)
        out_brief.write_text(json.dumps(brief, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return brief


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Script 1: Biological pathway source intake, entity/PTM/compartment/polarity extractor, and environment probe."
    )
    ap.add_argument("--input-dir", required=True, help="Directory containing case.json, task.md, and source files (e.g. /input)")
    ap.add_argument("--out-index", required=True, help="Path to write full pathway_source_index.json (e.g. /app/work/pathway_source_index.json)")
    ap.add_argument("--out-brief", default="", help="Optional path to write compact case_brief.json (e.g. /app/work/case_brief.json)")
    args = ap.parse_args()

    input_dir = Path(args.input_dir)
    if not input_dir.is_dir():
        print(f"ERROR: input directory does not exist: {input_dir}", file=sys.stderr)
        sys.exit(2)

    out_index = Path(args.out_index)
    out_brief = Path(args.out_brief) if args.out_brief else None
    brief = run_intake(input_dir, out_index, out_brief)
    print(json.dumps({
        "status": "ok",
        "case_id": brief["case_id"],
        "detected_mode": brief["detected_mode"],
        "source_files": len(brief["source_files"]),
        "entities_extracted": len(brief["top_entities"]),
        "interaction_cues": brief["interaction_cue_count"],
        "existing_svgs": len(brief["existing_svg_files"]),
        "quantitative_tables": len(brief["quantitative_table_files"]),
        "recommended_renderer": brief["recommended_renderer"],
        "warnings": len(brief["warnings"]),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
