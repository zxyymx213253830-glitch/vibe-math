#!/usr/bin/env python3
"""Script 1: Deterministic source intake, PDF/text/tabular extraction, OOXML
template/starting-deck inspection, font audit, and academic narrative indexer.

Outputs:
  - <work-dir>/case_brief.json   (case_id, output_contract, audience/time/slide constraints, env/font audit)
  - <work-dir>/talk_index.json   (narrative skeleton, figures, tables, equations, numbers, citations, limitations, locators)

Python 3.8+ stdlib baseline; gracefully accelerates with pymupdf/pdfplumber/pypdf/pdftotext,
Pillow, python-docx, pdftoppm, and fc-list when present.
"""

import argparse
import csv
import hashlib
import importlib
import json
import os
import posixpath
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import OrderedDict
from datetime import datetime, timezone

# XML namespaces for OOXML (.pptx / .potx / .docx)
NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
}

EMU_PER_INCH = 914400.0

PAPER_EXTS = {".pdf", ".md", ".markdown", ".txt", ".tex", ".latex", ".xml", ".html", ".htm", ".rst", ".docx"}
TABULAR_EXTS = {".csv", ".tsv", ".json", ".jsonl"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".svg", ".tif", ".tiff", ".bmp", ".webp"}
DECK_EXTS = {".pptx", ".potx"}

SECTION_PATTERNS = [
    ("abstract", r"(?i)^\s*(?:#{1,4}\s*)?(?:\d+[\.\)]\s*)?(?:abstract|摘\s*要)\b"),
    ("problem_motivation", r"(?i)^\s*(?:#{1,4}\s*)?(?:\d+[\.\)]\s*)?(?:introduction|background|motivation|problem(?:\s+statement|\s+formulation)?|related\s+work|引\s*言|研究背景|研究动机|问题定义|相关工作)\b"),
    ("research_question", r"(?i)^\s*(?:#{1,4}\s*)?(?:\d+[\.\)]\s*)?(?:research\s+questions?|contributions?|objectives?|核心问题|研究目标|主要贡献)\b"),
    ("method", r"(?i)^\s*(?:#{1,4}\s*)?(?:\d+[\.\)]\s*)?(?:methods?|methodology|approach|framework|model|architecture|algorithm|proposed|design|理论|方\s*法|模型|算法|框架|系统设计)\b"),
    ("experimental_setup", r"(?i)^\s*(?:#{1,4}\s*)?(?:\d+[\.\)]\s*)?(?:experiments?|experimental\s+setup|setup|datasets?|implementation(?:\s+details)?|evaluation\s+protocol|实\s*验设置|数据集|实验配置|实现细节)\b"),
    ("key_results", r"(?i)^\s*(?:#{1,4}\s*)?(?:\d+[\.\)]\s*)?(?:results?|main\s+results?|experimental\s+results?|evaluation|findings|performance|实\s*验结果|主要结果|性能评估|结果分析)\b"),
    ("ablation_comparison", r"(?i)^\s*(?:#{1,4}\s*)?(?:\d+[\.\)]\s*)?(?:ablation|sensitivity|comparison|analysis|error\s+analysis|case\s+study|消融|对比分析|敏感性分析|误差分析|案例分析)\b"),
    ("limitations_threats", r"(?i)^\s*(?:#{1,4}\s*)?(?:\d+[\.\)]\s*)?(?:limitations?|threats\s+to\s+validity|discussion|broader\s+impact|caveats|局限|不足|讨论|适用边界|风险)\b"),
    ("conclusions_future", r"(?i)^\s*(?:#{1,4}\s*)?(?:\d+[\.\)]\s*)?(?:conclusions?|summary|future\s+work|closing|结\s*论|总\s*结|未来工作|展望)\b"),
    ("references", r"(?i)^\s*(?:#{1,4}\s*)?(?:\d+[\.\)]\s*)?(?:references|bibliography|参考文献)\b"),
]

LIMITATION_SIGNAL_RE = re.compile(
    r"(?i)\b(limitation|limitations|caveat|caveats|assumption|assumptions|assume[sd]?|"
    r"however|nevertheless|fails?\s+when|degrades?\s+when|only\s+(?:tested|evaluated|validated)\s+on|"
    r"does\s+not\s+(?:generalize|handle|cover|support)|threat(?:s)?\s+to\s+validity|"
    r"future\s+work|out\s+of\s+scope|bottleneck|trade-?off|overhead|not\s+yet\s+tested)\b|"
    r"(?:局限|不足|假设|前提|仅在|尚未|难以泛化|失效|退化|误差来源|未来工作|适用边界|开销较大)"
)

FIG_REF_RE = re.compile(
    r"(?i)\b(?:Figures?|Figs?\.?)\s*([A-Z]?\d+(?:[a-z]|\.\d+)?)\b|"
    r"(?:图)\s*([A-Z]?\d+(?:[a-z]|\.\d+)?)"
)

TABLE_REF_RE = re.compile(
    r"(?i)\b(?:Tables?|Tabs?\.?)\s*([A-Z]?\d+(?:\.\d+)?)\b|"
    r"(?:表)\s*([A-Z]?\d+(?:\.\d+)?)"
)

EQ_REF_RE = re.compile(
    r"(?i)\b(?:Equations?|Eqs?\.?)\s*\(?([A-Z]?\d+(?:\.\d+)?)\)?|"
    r"(?:公式|式)\s*[\(（]?([A-Z]?\d+(?:\.\d+)?)[\)）]?"
)

NUMBER_METRIC_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"((?:[+\-\u2212]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|[+\-\u2212]?\d+(?:\.\d+)?)(?:[eE][+\-]?\d+)?)"
    r"(?:\s*(?:\u00b1|\+/-)\s*\d+(?:\.\d+)?)?"
    r"\s*(%|pp|pts|ms|us|ns|s|sec|min|h|hr|hrs|Hz|kHz|MHz|GHz|KB|MB|GB|TB|FLOPs|GFLOPs|TFLOPs|M|B|K|x|\u00d7|dB|fps|tok/s|W|mW|V|mV|nm|um|mm|cm|m|km|kg|g|mg|K|C|deg|倍|毫秒|秒|分钟|小时|万|亿|个|例|次|组)?"
    r"(?![A-Za-z0-9_])"
)

CITATION_RE = re.compile(
    r"\[(\d+(?:\s*[-,\u2013]\s*\d+)*)\]|"
    r"\(([A-Z][A-Za-z\-]+(?:\s+et\s+al\.?)?(?:\s*&\s*[A-Z][A-Za-z\-]+)?,\s*(?:19|20)\d{2}[a-z]?)\)"
)

CID_OR_GARBLE_RE = re.compile(r"\(cid:\d+\)|\ufffd|[\ue000-\uf8ff]")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def safe_read_text(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8", "utf-8-sig", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def load_preset_config(path):
    if path and os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    default_path = os.path.normpath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "resources", "talk_presets_rubric.json")
    )
    if os.path.isfile(default_path):
        with open(default_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def probe_environment(preset_cfg):
    mods = {}
    for mod_name, import_names in [
        ("python_pptx", ["pptx"]),
        ("pymupdf", ["pymupdf", "fitz"]),
        ("pdfplumber", ["pdfplumber"]),
        ("pypdf", ["pypdf", "PyPDF2"]),
        ("matplotlib", ["matplotlib"]),
        ("pillow", ["PIL"]),
        ("python_docx", ["docx"]),
    ]:
        ok = False
        for candidate in import_names:
            try:
                importlib.import_module(candidate)
                ok = True
                break
            except Exception:
                continue
        mods[mod_name] = ok

    tools = {}
    for tool in ("soffice", "libreoffice", "pdftoppm", "pdftotext", "fc-list", "tesseract", "xelatex", "pdflatex"):
        tools[tool] = shutil.which(tool)

    installed_fonts = []
    if tools.get("fc-list"):
        try:
            proc = subprocess.run(
                [tools["fc-list"], ":", "family"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=10,
                check=False,
            )
            if proc.returncode == 0:
                raw_out = proc.stdout.decode("utf-8", errors="replace")
                seen = set()
                for line in raw_out.splitlines():
                    for fam in line.split(","):
                        fam = fam.strip()
                        if fam and fam not in seen:
                            seen.add(fam)
                            installed_fonts.append(fam)
                installed_fonts.sort()
        except Exception:
            pass

    pref = preset_cfg.get("preferred_fallback_fonts", {})
    latin_prefs = pref.get("latin", ["DejaVu Sans", "Liberation Sans", "Carlito", "Arial"])
    cjk_prefs = pref.get("cjk", ["Noto Sans CJK SC", "WenQuanYi Zen Hei", "SimHei", "Microsoft YaHei"])

    lower_fonts = {f.lower(): f for f in installed_fonts}

    def match_font(candidates):
        for c in candidates:
            if c.lower() in lower_fonts:
                return lower_fonts[c.lower()]
            for lf, orig in lower_fonts.items():
                if c.lower() in lf:
                    return orig
        return None

    rec_latin = match_font(latin_prefs)
    rec_cjk = match_font(cjk_prefs)
    if not rec_cjk:
        for lf, orig in lower_fonts.items():
            if any(k in lf for k in ("cjk", "han", "yahei", "simhei", "simsun", "song", "hei", "kai", "wenquanyi", "pingfang", "noto sans sc")):
                rec_cjk = orig
                break

    return {
        "python_version": sys.version.split()[0],
        "python_modules": mods,
        "cli_tools": tools,
        "installed_fonts_count": len(installed_fonts),
        "installed_fonts_sample": installed_fonts[:60],
        "installed_fonts_all_lower": sorted(lower_fonts.keys()),
        "has_cjk_font": bool(rec_cjk),
        "recommended_latin_font": rec_latin or "DejaVu Sans",
        "recommended_cjk_font": rec_cjk,
    }


def detect_language(text):
    if not text:
        return "en"
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]{2,}", text))
    if cjk >= 40 and latin >= 40:
        if cjk > latin * 2.5:
            return "zh"
        if latin > cjk * 3.0:
            return "en"
        return "bilingual"
    return "zh" if cjk > latin else "en"


def extract_required_output_keys(output_contract):
    keys = []
    expected_files = []
    if isinstance(output_contract, dict):
        if "required_fields" in output_contract and isinstance(output_contract["required_fields"], list):
            for k in output_contract["required_fields"]:
                if isinstance(k, str) and k not in keys:
                    keys.append(k)
        if "required" in output_contract and isinstance(output_contract["required"], list):
            for k in output_contract["required"]:
                if isinstance(k, str) and k not in keys:
                    keys.append(k)
        if "fields" in output_contract and isinstance(output_contract["fields"], dict):
            for k in output_contract["fields"]:
                if k not in keys:
                    keys.append(k)
        if "properties" in output_contract and isinstance(output_contract["properties"], dict):
            for k in output_contract["properties"]:
                if k not in keys:
                    keys.append(k)
        if "schema" in output_contract and isinstance(output_contract["schema"], dict):
            sub_keys, sub_files = extract_required_output_keys(output_contract["schema"])
            for k in sub_keys:
                if k not in keys:
                    keys.append(k)
            for ef in sub_files:
                if ef not in expected_files:
                    expected_files.append(ef)
        meta_keys = {
            "required_fields", "required", "fields", "properties", "schema",
            "type", "description", "format", "files", "artifacts", "output_files",
            "expected_files", "notes", "version",
        }
        for k, v in output_contract.items():
            if k in ("files", "artifacts", "output_files", "expected_files"):
                if isinstance(v, list):
                    for item in v:
                        if isinstance(item, str) and item not in expected_files:
                            expected_files.append(item)
                        elif isinstance(item, dict) and item.get("path"):
                            if item["path"] not in expected_files:
                                expected_files.append(item["path"])
                elif isinstance(v, dict):
                    for _, val in v.items():
                        if isinstance(val, str) and val not in expected_files:
                            expected_files.append(val)
            elif k not in meta_keys and k not in keys:
                keys.append(k)
    elif isinstance(output_contract, list):
        for item in output_contract:
            if isinstance(item, str) and item not in keys:
                keys.append(item)
            elif isinstance(item, dict) and item.get("name"):
                if item["name"] not in keys:
                    keys.append(item["name"])
    return keys, expected_files


def parse_constraints_from_text_and_case(case_data, task_text, preset_cfg):
    combined = (task_text or "") + "\n" + json.dumps(case_data or {}, ensure_ascii=False)

    # Duration detection
    duration_sec = None
    for key in ("duration_sec", "time_budget_sec", "talk_duration_sec", "duration_seconds"):
        if isinstance(case_data, dict) and isinstance(case_data.get(key), (int, float)):
            duration_sec = int(case_data[key])
            break
    if duration_sec is None:
        for key in ("duration_min", "duration_minutes", "time_budget_min", "talk_duration_min", "duration"):
            val = case_data.get(key) if isinstance(case_data, dict) else None
            if isinstance(val, (int, float)):
                duration_sec = int(val * 60) if val <= 120 else int(val)
                break
            if isinstance(val, str):
                m = re.search(r"(\d+(?:\.\d+)?)\s*(?:min|minute|minutes|分钟|分)", val, re.I)
                if m:
                    duration_sec = int(float(m.group(1)) * 60)
                    break
    if duration_sec is None:
        m = re.search(
            r"(?:duration|time\s*budget|talk|presentation|时长|汇报时间|演讲时间|报告时间)[^\n\d]{0,25}(\d+(?:\.\d+)?)\s*(?:min|minute|minutes|-?min|分钟|分)",
            combined,
            re.I,
        )
        if not m:
            m = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:-?\s*min(?:ute)?s?|分钟)\s*(?:talk|presentation|oral|lightning|seminar|defense|汇报|报告|演讲|答辩)", combined, re.I)
        if m:
            duration_sec = int(float(m.group(1)) * 60)

    qa_budget_sec = None
    for key in ("qa_budget_sec", "qa_sec", "qa_duration_sec"):
        if isinstance(case_data, dict) and isinstance(case_data.get(key), (int, float)):
            qa_budget_sec = int(case_data[key])
            break
    if qa_budget_sec is None:
        m = re.search(r"(?:Q&A|QA|问答|提问)[^\n\d]{0,20}(\d+(?:\.\d+)?)\s*(?:min|minute|minutes|分钟|分)", combined, re.I)
        if m:
            qa_budget_sec = int(float(m.group(1)) * 60)

    # Slide count detection
    slide_min, slide_max, slide_exact = None, None, None
    if isinstance(case_data, dict):
        if isinstance(case_data.get("slide_count"), int):
            slide_exact = case_data["slide_count"]
        if isinstance(case_data.get("target_slides"), int):
            slide_exact = case_data["target_slides"]
        if isinstance(case_data.get("min_slides"), int):
            slide_min = case_data["min_slides"]
        if isinstance(case_data.get("max_slides"), int):
            slide_max = case_data["max_slides"]
        sc = case_data.get("slide_count_range") or case_data.get("target_slide_count")
        if isinstance(sc, list) and len(sc) == 2:
            slide_min, slide_max = int(sc[0]), int(sc[1])
        elif isinstance(sc, dict):
            slide_min = sc.get("min", slide_min)
            slide_max = sc.get("max", slide_max)
            slide_exact = sc.get("exact", slide_exact)

    if slide_min is None and slide_max is None and slide_exact is None:
        m_range = re.search(r"(\d+)\s*[-~\u2013\u2014至到]\s*(\d+)\s*(?:slides?|页|张)", combined, re.I)
        if m_range:
            a, b = int(m_range.group(1)), int(m_range.group(2))
            if 2 <= a <= b <= 80:
                slide_min, slide_max = a, b
        else:
            m_max = re.search(r"(?:<=|at\s+most|max(?:imum)?|不超过|最多)\s*(\d+)\s*(?:slides?|页|张)", combined, re.I)
            if m_max:
                slide_max = int(m_max.group(1))
            m_exact = re.search(r"(?:exactly|target|共|总共)\s*(\d+)\s*(?:slides?|页|张)", combined, re.I)
            if m_exact:
                slide_exact = int(m_exact.group(1))

    # Audience detection
    audience = None
    if isinstance(case_data, dict):
        raw_aud = str(case_data.get("audience") or case_data.get("target_audience") or "").strip()
        if raw_aud:
            low_a = raw_aud.lower()
            if any(k in low_a for k in ("group", "lab", "组会", "课题组", "内部")):
                audience = "research_group"
            elif any(k in low_a for k in ("defense", "thesis", "committee", "答辩", "学位")):
                audience = "thesis_committee"
            elif any(k in low_a for k in ("grant", "review", "funding", "milestone", "评审", "结题", "中期", "基金")):
                audience = "grant_reviewers"
            elif any(k in low_a for k in ("interdisciplinary", "general", "broad", "跨学科", "通识")):
                audience = "interdisciplinary_panel"
            elif any(k in low_a for k in ("conference", "peer", "workshop", "academic", "会议", "同行", "学术")):
                audience = "conference_peers"
            else:
                audience = raw_aud

    if not audience:
        low_t = (task_text or "").lower()
        if any(k in low_t for k in ("组会", "group meeting", "lab meeting", "课题组")):
            audience = "research_group"
        elif any(k in low_t for k in ("答辩", "thesis defense", "dissertation", "committee")):
            audience = "thesis_committee"
        elif any(k in low_t for k in ("评审", "grant review", "milestone review", "结题", "中期检查")):
            audience = "grant_reviewers"
        elif any(k in low_t for k in ("跨学科", "interdisciplinary", "general scientific")):
            audience = "interdisciplinary_panel"
        else:
            audience = "conference_peers"

    # Preset selection
    preset = None
    if isinstance(case_data, dict) and case_data.get("preset") in preset_cfg.get("talk_presets", {}):
        preset = case_data["preset"]
    if not preset:
        if audience == "research_group" and (duration_sec is None or duration_sec >= 900):
            preset = "group_meeting"
        elif audience == "grant_reviewers" and (duration_sec is None or 600 <= duration_sec <= 1200):
            preset = "grant_review"
        elif audience == "thesis_committee" and (duration_sec is None or duration_sec >= 1200):
            preset = "25min_defense"
        elif duration_sec is not None:
            if duration_sec <= 360:
                preset = "5min_lightning"
            elif duration_sec <= 630:
                preset = "10min_short"
            elif duration_sec <= 780:
                preset = "12min_conference"
            elif duration_sec <= 1080:
                preset = "15min_conference"
            else:
                preset = "25min_defense"
        else:
            preset = "12min_conference"

    preset_info = preset_cfg.get("talk_presets", {}).get(preset, {})
    if duration_sec is None:
        duration_sec = int(preset_info.get("default_duration_sec", 720))
    if qa_budget_sec is None:
        qa_budget_sec = int(preset_info.get("qa_budget_sec", 180))
    if slide_exact is not None:
        slide_min = slide_min or slide_exact
        slide_max = slide_max or slide_exact
    else:
        rec_range = preset_info.get("recommended_main_slides", [8, 12])
        if slide_min is None:
            slide_min = rec_range[0]
        if slide_max is None:
            slide_max = rec_range[1]

    # Language
    lang = None
    if isinstance(case_data, dict) and case_data.get("language"):
        lang = str(case_data["language"]).lower()
    if not lang:
        lang = detect_language(task_text or "")

    # Talk goal
    talk_goal = ""
    if isinstance(case_data, dict):
        talk_goal = str(case_data.get("talk_goal") or case_data.get("objective") or case_data.get("goal") or "").strip()

    return {
        "preset": preset,
        "audience": audience,
        "duration_sec": duration_sec,
        "qa_budget_sec": qa_budget_sec,
        "slide_count": {"min": slide_min, "max": slide_max, "exact": slide_exact},
        "language": lang,
        "talk_goal": talk_goal,
    }


def read_image_dimensions(path):
    """Return (width, height, format_name) using PIL or stdlib binary header parsing."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            return int(im.width), int(im.height), str(im.format or os.path.splitext(path)[1].lstrip(".")).upper()
    except Exception:
        pass

    ext = os.path.splitext(path)[1].lower()
    try:
        with open(path, "rb") as f:
            head = f.read(32)
            if ext == ".png" and len(head) >= 24 and head[:8] == b"\x89PNG\r\n\x1a\n":
                w, h = struct.unpack(">II", head[16:24])
                return int(w), int(h), "PNG"
            if ext in (".jpg", ".jpeg") and head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    marker = f.read(2)
                    if len(marker) < 2:
                        break
                    while marker[0] != 0xFF:
                        marker = marker[1:] + f.read(1)
                        if len(marker) < 2:
                            break
                    if marker[1] in (0xC0, 0xC1, 0xC2, 0xC3):
                        f.read(3)
                        h, w = struct.unpack(">HH", f.read(4))
                        return int(w), int(h), "JPEG"
                    if marker[1] in (0xD8, 0xD9):
                        continue
                    seg_len_b = f.read(2)
                    if len(seg_len_b) < 2:
                        break
                    seg_len = struct.unpack(">H", seg_len_b)[0]
                    f.seek(max(0, seg_len - 2), os.SEEK_CUR)
            if ext == ".svg":
                txt, _ = safe_read_text(path)
                mw = re.search(r'width\s*=\s*"(\d+(?:\.\d+)?)', txt)
                mh = re.search(r'height\s*=\s*"(\d+(?:\.\d+)?)', txt)
                if mw and mh:
                    return int(float(mw.group(1))), int(float(mh.group(1))), "SVG"
                mv = re.search(r'viewBox\s*=\s*"[\d\.\-\s]+\s+([\d\.]+)\s+([\d\.]+)"', txt)
                if mv:
                    return int(float(mv.group(1))), int(float(mv.group(2))), "SVG"
                return None, None, "SVG"
    except Exception:
        pass
    return None, None, ext.lstrip(".").upper()


def inspect_ooxml_deck(path, rel_path, installed_fonts_lower, case_data=None):
    """Pure-Python OOXML (.pptx / .potx) deep inspector for masters, layouts, theme, fonts, and slides."""
    info = {
        "file": rel_path,
        "abs_path": os.path.abspath(path),
        "extension": os.path.splitext(path)[1].lower(),
        "valid_ooxml": False,
        "role": "template",
        "slide_size_in": None,
        "aspect_ratio": None,
        "theme_fonts": {},
        "theme_colors": {},
        "layouts": [],
        "slides": [],
        "fonts_used": [],
        "missing_fonts_in_env": [],
        "warnings": [],
    }
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            if "ppt/presentation.xml" not in names:
                info["warnings"].append("Missing ppt/presentation.xml inside archive")
                return info
            info["valid_ooxml"] = True

            # Presentation slide size & slide ordering
            pres_root = ET.fromstring(zf.read("ppt/presentation.xml"))
            sld_sz = pres_root.find("p:sldSz", NS)
            if sld_sz is not None:
                cx = int(sld_sz.attrib.get("cx", 0))
                cy = int(sld_sz.attrib.get("cy", 0))
                if cx > 0 and cy > 0:
                    w_in = round(cx / EMU_PER_INCH, 3)
                    h_in = round(cy / EMU_PER_INCH, 3)
                    info["slide_size_in"] = {"width": w_in, "height": h_in}
                    ratio = round(w_in / h_in, 2)
                    info["aspect_ratio"] = "16:9" if abs(ratio - 1.78) < 0.08 else ("4:3" if abs(ratio - 1.33) < 0.08 else str(ratio))

            # Theme colors & fonts
            theme_files = sorted(n for n in names if re.match(r"^ppt/theme/theme\d+\.xml$", n))
            fonts_seen = set()
            if theme_files:
                t_root = ET.fromstring(zf.read(theme_files[0]))
                clr = t_root.find(".//a:clrScheme", NS)
                if clr is not None:
                    for child in clr:
                        tag = child.tag.split("}")[-1]
                        srgb = child.find("a:srgbClr", NS)
                        sys_c = child.find("a:sysClr", NS)
                        if srgb is not None:
                            info["theme_colors"][tag] = "#" + srgb.attrib.get("val", "")
                        elif sys_c is not None:
                            info["theme_colors"][tag] = "#" + sys_c.attrib.get("lastClr", sys_c.attrib.get("val", ""))
                fscheme = t_root.find(".//a:fontScheme", NS)
                if fscheme is not None:
                    for sec_tag, label in (("a:majorFont", "major"), ("a:minorFont", "minor")):
                        sec = fscheme.find(sec_tag, NS)
                        if sec is not None:
                            lat = sec.find("a:latin", NS)
                            ea = sec.find("a:ea", NS)
                            lat_f = lat.attrib.get("typeface", "") if lat is not None else ""
                            ea_f = ea.attrib.get("typeface", "") if ea is not None else ""
                            info["theme_fonts"][label] = {"latin": lat_f, "east_asian": ea_f}
                            for fn in (lat_f, ea_f):
                                if fn and not fn.startswith("+"):
                                    fonts_seen.add(fn)

            # Slide layouts
            layout_files = sorted(
                (n for n in names if re.match(r"^ppt/slideLayouts/slideLayout\d+\.xml$", n)),
                key=lambda s: int(re.search(r"(\d+)\.xml$", s).group(1)),
            )
            layout_name_by_path = {}
            for idx, lf in enumerate(layout_files):
                l_root = ET.fromstring(zf.read(lf))
                c_sld = l_root.find("p:cSld", NS)
                lname = c_sld.attrib.get("name", f"Layout_{idx}") if c_sld is not None else f"Layout_{idx}"
                layout_name_by_path[lf] = lname
                placeholders = []
                for sp in l_root.findall(".//p:sp", NS):
                    ph = sp.find(".//p:ph", NS)
                    if ph is not None:
                        placeholders.append({
                            "type": ph.attrib.get("type", "body"),
                            "idx": ph.attrib.get("idx", "0"),
                        })
                info["layouts"].append({
                    "layout_index": idx,
                    "layout_name": lname,
                    "path": lf,
                    "placeholders": placeholders,
                })

            # Map presentation.xml.rels to get ordered slides
            pres_rels = {}
            if "ppt/_rels/presentation.xml.rels" in names:
                pr_root = ET.fromstring(zf.read("ppt/_rels/presentation.xml.rels"))
                for rel in pr_root.findall("rel:Relationship", NS):
                    rid = rel.attrib.get("Id")
                    tgt = rel.attrib.get("Target", "")
                    pres_rels[rid] = posixpath.normpath(posixpath.join("ppt", tgt.lstrip("/")))

            ordered_slides = []
            for sld_id in pres_root.findall(".//p:sldIdLst/p:sldId", NS):
                rid = sld_id.attrib.get(f"{{{NS['r']}}}id")
                if rid and rid in pres_rels and pres_rels[rid] in names:
                    ordered_slides.append(pres_rels[rid])
            if not ordered_slides:
                ordered_slides = sorted(
                    (n for n in names if re.match(r"^ppt/slides/slide\d+\.xml$", n)),
                    key=lambda s: int(re.search(r"(\d+)\.xml$", s).group(1)),
                )

            non_empty_slide_count = 0
            for s_idx, sf in enumerate(ordered_slides, start=1):
                s_root = ET.fromstring(zf.read(sf))
                # Resolve slide rels -> layout & notes
                s_rels_path = posixpath.join(posixpath.dirname(sf), "_rels", posixpath.basename(sf) + ".rels")
                slide_layout_name = None
                notes_path = None
                if s_rels_path in names:
                    sr_root = ET.fromstring(zf.read(s_rels_path))
                    for rel in sr_root.findall("rel:Relationship", NS):
                        rtype = rel.attrib.get("Type", "")
                        tgt = rel.attrib.get("Target", "")
                        resolved = posixpath.normpath(posixpath.join(posixpath.dirname(sf), tgt))
                        if "slideLayout" in rtype:
                            slide_layout_name = layout_name_by_path.get(resolved, posixpath.basename(resolved))
                        elif "notesSlide" in rtype:
                            notes_path = resolved

                # Extract title, body paragraphs, fonts, images, tables
                title_text = ""
                body_lines = []
                for sp in s_root.findall(".//p:sp", NS):
                    ph = sp.find(".//p:ph", NS)
                    ph_type = ph.attrib.get("type", "") if ph is not None else ""
                    paras = []
                    for p_el in sp.findall(".//a:p", NS):
                        runs = [t.text for t in p_el.findall(".//a:t", NS) if t.text]
                        line = "".join(runs).strip()
                        if line:
                            paras.append(line)
                    if not paras:
                        continue
                    if ph_type in ("title", "ctrTitle") and not title_text:
                        title_text = " ".join(paras)
                    else:
                        body_lines.extend(paras)

                for f_el in s_root.findall(".//a:latin", NS) + s_root.findall(".//a:ea", NS):
                    tf = f_el.attrib.get("typeface", "")
                    if tf and not tf.startswith("+"):
                        fonts_seen.add(tf)

                pic_count = len(s_root.findall(".//p:pic", NS))
                tbl_count = len(s_root.findall(".//a:tbl", NS))

                notes_text = ""
                if notes_path and notes_path in names:
                    n_root = ET.fromstring(zf.read(notes_path))
                    n_lines = []
                    for sp in n_root.findall(".//p:sp", NS):
                        ph = sp.find(".//p:ph", NS)
                        if ph is not None and ph.attrib.get("type") in ("sldNum", "hdr", "ftr", "dt"):
                            continue
                        for p_el in sp.findall(".//a:p", NS):
                            runs = [t.text for t in p_el.findall(".//a:t", NS) if t.text]
                            line = "".join(runs).strip()
                            if line:
                                n_lines.append(line)
                    notes_text = "\n".join(n_lines)

                full_s_text = (title_text + " " + " ".join(body_lines)).strip()
                if len(full_s_text) > 10:
                    non_empty_slide_count += 1

                info["slides"].append({
                    "slide_index": s_idx,
                    "xml_path": sf,
                    "layout_name": slide_layout_name,
                    "title": title_text,
                    "body_lines": body_lines,
                    "notes": notes_text,
                    "picture_count": pic_count,
                    "table_count": tbl_count,
                    "char_count": len(full_s_text),
                    "word_count": len(re.findall(r"[A-Za-z0-9_]+", full_s_text)),
                })

            info["fonts_used"] = sorted(fonts_seen)
            if installed_fonts_lower:
                inst_set = set(installed_fonts_lower)
                for fn in info["fonts_used"]:
                    fl = fn.lower()
                    if fl not in inst_set and not any(fl in x or x in fl for x in inst_set):
                        info["missing_fonts_in_env"].append(fn)
                if info["missing_fonts_in_env"]:
                    info["warnings"].append(
                        "[FONT_MISSING_IN_ENV] Template/deck fonts not found in fc-list: "
                        + ", ".join(info["missing_fonts_in_env"])
                    )

            # Classify role: template vs starting_deck
            low_name = rel_path.lower()
            explicit_tpl = str((case_data or {}).get("template_path") or (case_data or {}).get("template") or "").lower()
            explicit_start = str((case_data or {}).get("starting_deck") or (case_data or {}).get("draft_deck") or (case_data or {}).get("input_deck") or "").lower()
            if explicit_start and (os.path.basename(low_name) in explicit_start or low_name in explicit_start):
                info["role"] = "starting_deck"
            elif explicit_tpl and (os.path.basename(low_name) in explicit_tpl or low_name in explicit_tpl):
                info["role"] = "template"
            elif info["extension"] == ".potx" or any(k in low_name for k in ("template", "master", "theme", "模板", "母版")):
                info["role"] = "template"
            elif any(k in low_name for k in ("draft", "start", "existing", "initial", "deck", "初稿", "原稿", "旧版")) or non_empty_slide_count >= 3:
                info["role"] = "starting_deck"
            else:
                info["role"] = "template"
    except Exception as exc:
        info["warnings"].append(f"Failed to inspect OOXML archive: {exc}")
    return info


def extract_pdf_document(path, rel_path, work_dir, extract_images=True, render_pages=False, max_pages=120, min_w=300, min_h=200):
    """Extract PDF page-by-page text with fallback cascade and optional image extraction."""
    pages = []
    backend = None
    warnings = []
    extracted_assets = []

    # 1. Try PyMuPDF
    fitz_mod = None
    for candidate in ("pymupdf", "fitz"):
        try:
            fitz_mod = importlib.import_module(candidate)
            break
        except Exception:
            continue

    if fitz_mod is not None:
        try:
            doc = fitz_mod.open(path)
            backend = "pymupdf"
            total_pages = min(len(doc), max_pages)
            if len(doc) > max_pages:
                warnings.append(f"PDF truncated at max_pages={max_pages} (actual={len(doc)})")
            img_out_dir = os.path.join(work_dir, "extracted_figures")
            page_out_dir = os.path.join(work_dir, "pdf_pages")
            stem = re.sub(r"[^A-Za-z0-9_\-]+", "_", os.path.splitext(os.path.basename(rel_path))[0])
            seen_xrefs = set()

            for pno in range(total_pages):
                page = doc[pno]
                txt = page.get_text("text") or ""
                pages.append({"page": pno + 1, "text": txt})
                if len(txt.strip()) < 30:
                    warnings.append(f"Low text density on {rel_path}:p{pno+1} (possibly figure-only or scanned page)")

                if extract_images:
                    try:
                        imgs = page.get_images(full=True)
                        for i_idx, img_info in enumerate(imgs, start=1):
                            xref = img_info[0]
                            if xref in seen_xrefs:
                                continue
                            seen_xrefs.add(xref)
                            base = doc.extract_image(xref)
                            w = int(base.get("width", 0))
                            h = int(base.get("height", 0))
                            if w < 64 or h < 64:
                                continue  # skip tiny icons/bullets
                            ext = base.get("ext", "png")
                            os.makedirs(img_out_dir, exist_ok=True)
                            out_name = f"{stem}_p{pno+1}_img{i_idx}.{ext}"
                            out_path = os.path.join(img_out_dir, out_name)
                            with open(out_path, "wb") as f_img:
                                f_img.write(base["image"])
                            low_res = (w < min_w or h < min_h)
                            asset = {
                                "asset_id": f"{stem}:p{pno+1}:img{i_idx}",
                                "source_file": rel_path,
                                "source_locator": f"{rel_path}:p{pno+1}",
                                "extracted_path": out_path,
                                "width_px": w,
                                "height_px": h,
                                "format": ext.upper(),
                                "low_res_warning": low_res,
                                "status": "low_res_warning" if low_res else "verified_asset",
                            }
                            extracted_assets.append(asset)
                            if low_res:
                                warnings.append(
                                    f"[LOW_RES_FIGURE] Extracted image {out_name} ({w}x{h}px) from {rel_path}:p{pno+1} is below {min_w}x{min_h}px"
                                )
                    except Exception as exc_img:
                        warnings.append(f"Image extraction warning on {rel_path}:p{pno+1}: {exc_img}")

                if render_pages:
                    try:
                        os.makedirs(page_out_dir, exist_ok=True)
                        pix = page.get_pixmap(dpi=150)
                        pix.save(os.path.join(page_out_dir, f"{stem}_p{pno+1:02d}.png"))
                    except Exception:
                        pass
            doc.close()
        except Exception as exc:
            warnings.append(f"pymupdf failed on {rel_path}: {exc}")
            pages = []
            backend = None

    # 2. Try pdfplumber
    if not pages:
        try:
            import pdfplumber
            with pdfplumber.open(path) as pdf:
                backend = "pdfplumber"
                for pno, page in enumerate(pdf.pages[:max_pages], start=1):
                    txt = page.extract_text() or ""
                    pages.append({"page": pno, "text": txt})
        except Exception:
            pages = []

    # 3. Try pypdf
    if not pages:
        for mod_name in ("pypdf", "PyPDF2"):
            try:
                mod = importlib.import_module(mod_name)
                reader = mod.PdfReader(path)
                backend = mod_name
                for pno, page in enumerate(reader.pages[:max_pages], start=1):
                    txt = page.extract_text() or ""
                    pages.append({"page": pno, "text": txt})
                break
            except Exception:
                pages = []

    # 4. Try pdftotext CLI
    if not pages and shutil.which("pdftotext"):
        try:
            proc = subprocess.run(
                [shutil.which("pdftotext"), "-layout", path, "-"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
                check=False,
            )
            if proc.returncode == 0:
                backend = "pdftotext"
                raw = proc.stdout.decode("utf-8", errors="replace")
                raw_pages = raw.split("\x0c")
                for pno, ptxt in enumerate(raw_pages[:max_pages], start=1):
                    if ptxt.strip() or pno < len(raw_pages):
                        pages.append({"page": pno, "text": ptxt})
        except Exception as exc:
            warnings.append(f"pdftotext failed on {rel_path}: {exc}")

    if not pages:
        backend = "unreadable"
        warnings.append(f"[UNREADABLE_PDF] Could not extract text from {rel_path} via pymupdf/pdfplumber/pypdf/pdftotext")

    # Optional pdftoppm fallback for render_pages
    if render_pages and backend != "pymupdf" and shutil.which("pdftoppm"):
        try:
            page_out_dir = os.path.join(work_dir, "pdf_pages")
            os.makedirs(page_out_dir, exist_ok=True)
            stem = re.sub(r"[^A-Za-z0-9_\-]+", "_", os.path.splitext(os.path.basename(rel_path))[0])
            subprocess.run(
                [shutil.which("pdftoppm"), "-png", "-r", "150", path, os.path.join(page_out_dir, stem)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=60,
                check=False,
            )
        except Exception:
            pass

    return pages, backend, warnings, extracted_assets


def extract_docx_lines(path):
    """Extract paragraph lines and tables from .docx via python-docx or pure-Python XML."""
    lines = []
    tables = []
    try:
        import docx
        d = docx.Document(path)
        for p in d.paragraphs:
            if p.text.strip():
                lines.append(p.text.strip())
        for t_idx, tbl in enumerate(d.tables, start=1):
            rows = []
            for row in tbl.rows:
                rows.append([c.text.strip() for c in row.cells])
            if rows:
                tables.append({"table_idx": t_idx, "headers": rows[0], "rows": rows[1:]})
        return lines, tables, "python-docx"
    except Exception:
        pass

    try:
        with zipfile.ZipFile(path, "r") as zf:
            if "word/document.xml" in zf.namelist():
                root = ET.fromstring(zf.read("word/document.xml"))
                for p in root.findall(".//w:p", NS):
                    txt = "".join(t.text for t in p.findall(".//w:t", NS) if t.text).strip()
                    if txt:
                        lines.append(txt)
                for t_idx, tbl in enumerate(root.findall(".//w:tbl", NS), start=1):
                    rows = []
                    for tr in tbl.findall(".//w:tr", NS):
                        rvals = []
                        for tc in tr.findall(".//w:tc", NS):
                            rvals.append("".join(t.text for t in tc.findall(".//w:t", NS) if t.text).strip())
                        rows.append(rvals)
                    if rows:
                        tables.append({"table_idx": t_idx, "headers": rows[0], "rows": rows[1:]})
        return lines, tables, "ooxml-stdlib"
    except Exception:
        return lines, tables, "failed"


def strip_markup_lines(text, ext):
    if ext in (".xml", ".html", ".htm"):
        text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
        text = re.sub(r"(?i)</?(p|div|sec|title|tr|li|h[1-6]|br|caption|fig|table-wrap)[^>]*>", "\n", text)
        text = re.sub(r"<[^>]+>", " ", text)
    return text.splitlines()


def extract_markdown_tables(lines, rel_path, page_num=None):
    """Parse GitHub-flavored Markdown tables from text lines."""
    found = []
    i = 0
    while i + 1 < len(lines):
        line = lines[i].strip()
        nxt = lines[i + 1].strip()
        if "|" in line and re.match(r"^\|?[\s:\-]+\|[\s:\-|]+$", nxt):
            headers = [c.strip() for c in line.strip("|").split("|")]
            rows = []
            start_ln = i + 1
            j = i + 2
            while j < len(lines) and "|" in lines[j].strip():
                r_cells = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                rows.append(r_cells)
                j += 1
            loc = f"{rel_path}:p{page_num}:L{start_ln}" if page_num else f"{rel_path}:L{start_ln}"
            found.append({
                "headers": headers,
                "rows": rows,
                "locator": loc,
            })
            i = j
        else:
            i += 1
    return found


def index_text_units(units, rel_path, index_acc, doc_warnings):
    """Index structured text units: each unit is {'page': int|None, 'lines': [str]}."""
    current_bucket = "title_authors"
    first_nonempty_lines = []
    garble_locs = []

    for unit in units:
        pno = unit.get("page")
        lines = unit.get("lines", [])

        # Markdown tables inside this unit
        md_tables = extract_markdown_tables(lines, rel_path, page_num=pno)
        for mt in md_tables:
            t_num = len(index_acc["tables"]) + 1
            tid = f"Table {t_num}"
            # Check previous 2 lines for explicit Table caption
            cap = ""
            m_loc = re.search(r":L(\d+)$", mt["locator"])
            if m_loc:
                ln0 = int(m_loc.group(1)) - 1
                for back in range(max(0, ln0 - 3), ln0):
                    cand = lines[back].strip()
                    if TABLE_REF_RE.search(cand):
                        cap = cand
                        m_id = TABLE_REF_RE.search(cand)
                        num_str = m_id.group(1) or m_id.group(2)
                        tid = f"Table {num_str}"
                        break
            norm_id = "table:" + re.sub(r"[^a-z0-9\.]+", "", tid.lower().replace("table", ""))
            entry = {
                "table_id": tid,
                "norm_id": norm_id,
                "caption": cap[:240],
                "locator": mt["locator"],
                "headers": mt["headers"],
                "rows": mt["rows"][:30],
            }
            if norm_id in index_acc["_table_map"]:
                existing_t = index_acc["_table_map"][norm_id]
                if not existing_t.get("headers"):
                    existing_t["headers"] = entry["headers"]
                    existing_t["rows"] = entry["rows"]
                    existing_t["locator"] = entry["locator"]
                if cap and not existing_t.get("caption"):
                    existing_t["caption"] = entry["caption"]
            else:
                index_acc["_table_map"][norm_id] = entry
                index_acc["tables"].append(entry)

        for l_idx, raw_line in enumerate(lines, start=1):
            line = raw_line.strip()
            if not line:
                continue
            loc = f"{rel_path}:p{pno}:L{l_idx}" if pno else f"{rel_path}:L{l_idx}"

            if len(first_nonempty_lines) < 5:
                first_nonempty_lines.append({"text": line[:300], "locator": loc})

            # Formula/CID garble detection
            if CID_OR_GARBLE_RE.search(line):
                garble_locs.append(loc)
                doc_warnings.append(f"[FORMULA_CHECK_REQUIRED] Garbled glyph/CID token detected at {loc}")

            # Section transitions
            matched_sec = None
            if len(line) <= 100:
                for sec_key, pat in SECTION_PATTERNS:
                    if re.match(pat, line):
                        matched_sec = sec_key
                        break
            if matched_sec:
                current_bucket = matched_sec

            if current_bucket != "references":
                bucket_list = index_acc["narrative_skeleton"].setdefault(current_bucket, [])
                if len(bucket_list) < 40:
                    bucket_list.append({"text": line[:400], "locator": loc})

            # Figures
            for m in FIG_REF_RE.finditer(line):
                fid_num = (m.group(1) or m.group(2)).strip()
                norm_id = f"fig:{fid_num.lower()}"
                existing = index_acc["_fig_map"].get(norm_id)
                is_caption = bool(re.match(r"^(?:Figures?|Figs?\.?|图)\s*" + re.escape(fid_num) + r"\s*[:\.\-：]", line, re.I))
                if existing is None:
                    entry = {
                        "fig_id": f"Fig. {fid_num}",
                        "norm_id": norm_id,
                        "caption": line[:280] if is_caption else "",
                        "mention_context": line[:240],
                        "locator": loc,
                        "matched_asset": None,
                        "image_status": "missing_image_asset",
                    }
                    index_acc["_fig_map"][norm_id] = entry
                    index_acc["figures"].append(entry)
                elif is_caption and not existing["caption"]:
                    existing["caption"] = line[:280]
                    existing["locator"] = loc

            # Tables mentioned in prose
            for m in TABLE_REF_RE.finditer(line):
                tid_num = (m.group(1) or m.group(2)).strip()
                norm_id = f"table:{tid_num.lower()}"
                if norm_id not in index_acc["_table_map"]:
                    entry = {
                        "table_id": f"Table {tid_num}",
                        "norm_id": norm_id,
                        "caption": line[:280],
                        "locator": loc,
                        "headers": [],
                        "rows": [],
                    }
                    index_acc["_table_map"][norm_id] = entry
                    index_acc["tables"].append(entry)
                else:
                    if re.match(r"^(?:Tables?|Tabs?\.?|表)\s*" + re.escape(tid_num) + r"\s*[:\.\-：]", line, re.I):
                        index_acc["_table_map"][norm_id]["caption"] = line[:280]
                        index_acc["_table_map"][norm_id]["locator"] = loc

            # Equations
            for m in EQ_REF_RE.finditer(line):
                eid_num = (m.group(1) or m.group(2)).strip()
                norm_id = f"eq:{eid_num.lower()}"
                if norm_id not in index_acc["_eq_map"]:
                    entry = {
                        "eq_id": f"Eq. ({eid_num})",
                        "norm_id": norm_id,
                        "snippet": line[:240],
                        "locator": loc,
                        "garble_flag": bool(CID_OR_GARBLE_RE.search(line)),
                    }
                    index_acc["_eq_map"][norm_id] = entry
                    index_acc["equations"].append(entry)

            # Quantitative numbers / metrics
            if current_bucket != "references":
                for m in NUMBER_METRIC_RE.finditer(line):
                    raw_full = m.group(0).strip()
                    num_part = m.group(1).replace(",", "").replace("\u2212", "-")
                    unit = (m.group(2) or "").strip()
                    try:
                        val = float(num_part)
                    except ValueError:
                        continue
                    # Record raw numeric value & context
                    ctx_start = max(0, m.start() - 40)
                    ctx_end = min(len(line), m.end() + 40)
                    index_acc["_num_raw_set"].add(raw_full)
                    index_acc["_num_val_set"].add(num_part.lstrip("+"))
                    if len(index_acc["numbers_metrics"]) < 1500:
                        index_acc["numbers_metrics"].append({
                            "raw": raw_full,
                            "value": val,
                            "unit": unit,
                            "context": line[ctx_start:ctx_end].strip(),
                            "locator": loc,
                            "section": current_bucket,
                        })

            # Citations
            for m in CITATION_RE.finditer(line):
                ctag = m.group(1) or m.group(2)
                if ctag and ctag not in index_acc["_cit_set"]:
                    index_acc["_cit_set"].add(ctag)
                    index_acc["citations"].append({"citation": ctag, "locator": loc})

            # Limitations / caveats
            if current_bucket != "references" and LIMITATION_SIGNAL_RE.search(line):
                if len(index_acc["limitations_caveats"]) < 60:
                    index_acc["limitations_caveats"].append({
                        "text": line[:320],
                        "locator": loc,
                        "section": current_bucket,
                    })

    if first_nonempty_lines and not index_acc["narrative_skeleton"].get("title_authors"):
        index_acc["narrative_skeleton"]["title_authors"] = first_nonempty_lines

    return garble_locs


def match_figures_to_assets(figures, figure_assets):
    """Link indexed figure IDs (e.g., Fig. 2) to standalone or PDF-extracted image assets."""
    for fig in figures:
        num_m = re.search(r"(\d+)", fig["fig_id"])
        num_s = num_m.group(1) if num_m else ""
        # 1. Exact filename match (fig2, figure_2, fig-2)
        matched = None
        if num_s:
            pat = re.compile(rf"(?i)(?:fig(?:ure)?|图)[_\-\s]*0*{re.escape(num_s)}(?:\D|$)")
            for asset in figure_assets:
                fname = os.path.basename(asset.get("extracted_path") or asset.get("abs_path") or "")
                if pat.search(fname):
                    matched = asset
                    break
        # 2. Same PDF page match for PDF-extracted figures
        if matched is None and ":p" in fig.get("locator", ""):
            fig_page_prefix = ":".join(fig["locator"].split(":")[:2])
            for asset in figure_assets:
                if asset.get("source_locator") == fig_page_prefix:
                    matched = asset
                    break
        if matched is not None:
            fig["matched_asset"] = matched.get("extracted_path") or matched.get("abs_path")
            fig["asset_dimensions"] = {
                "width_px": matched.get("width_px"),
                "height_px": matched.get("height_px"),
            }
            fig["image_status"] = "low_res_warning" if matched.get("low_res_warning") else "verified_asset"


def main():
    ap = argparse.ArgumentParser(description="Academic presentation source intake, OOXML template inspector, and narrative indexer.")
    ap.add_argument("--input-dir", default="/input", help="Directory containing case.json, task.md, source paper, and templates.")
    ap.add_argument("--work-dir", default="/app/work", help="Scratch working directory for intermediate indices.")
    ap.add_argument("--preset-config", default="", help="Optional path to talk_presets_rubric.json.")
    ap.add_argument("--extract-pdf-images", action="store_true", default=True, help="Extract embedded raster figures from PDFs when PyMuPDF is available.")
    ap.add_argument("--no-extract-pdf-images", dest="extract_pdf_images", action="store_false", help="Disable PDF embedded image extraction.")
    ap.add_argument("--render-pdf-pages", action="store_true", default=False, help="Render PDF pages to PNG under <work-dir>/pdf_pages/.")
    ap.add_argument("--max-pdf-pages", type=int, default=120, help="Maximum PDF pages to parse per document.")
    args = ap.parse_args()

    input_dir = os.path.abspath(args.input_dir)
    work_dir = os.path.abspath(args.work_dir)
    os.makedirs(work_dir, exist_ok=True)

    preset_cfg = load_preset_config(args.preset_config)
    vis_cfg = preset_cfg.get("visual_quality_thresholds", {})
    min_w = int(vis_cfg.get("min_image_width_px", 300))
    min_h = int(vis_cfg.get("min_image_height_px", 200))

    env_info = probe_environment(preset_cfg)

    # 1. Read case.json and task.md
    case_json_path = os.path.join(input_dir, "case.json")
    case_data = {}
    case_json_present = False
    if os.path.isfile(case_json_path):
        try:
            with open(case_json_path, "r", encoding="utf-8") as f:
                case_data = json.load(f)
            case_json_present = True
        except Exception as exc:
            case_data = {"_parse_error": str(exc)}

    task_md_path = os.path.join(input_dir, "task.md")
    task_text = ""
    if os.path.isfile(task_md_path):
        task_text, _ = safe_read_text(task_md_path)

    case_id = None
    for k in ("case_id", "id", "task_id"):
        if isinstance(case_data, dict) and case_data.get(k):
            case_id = str(case_data[k])
            break
    if not case_id:
        case_id = os.path.basename(input_dir.rstrip(os.sep)) or "unknown_case"

    output_contract = case_data.get("output_contract", {}) if isinstance(case_data, dict) else {}
    req_keys, exp_files = extract_required_output_keys(output_contract)
    constraints = parse_constraints_from_text_and_case(case_data, task_text, preset_cfg)

    # 2. Discover and ingest all input files
    index_acc = {
        "narrative_skeleton": OrderedDict((k, []) for k in (
            "title_authors", "abstract", "problem_motivation", "research_question",
            "method", "experimental_setup", "key_results", "ablation_comparison",
            "limitations_threats", "conclusions_future",
        )),
        "figures": [],
        "tables": [],
        "equations": [],
        "numbers_metrics": [],
        "citations": [],
        "limitations_caveats": [],
        "_fig_map": {},
        "_table_map": {},
        "_eq_map": {},
        "_num_raw_set": set(),
        "_num_val_set": set(),
        "_cit_set": set(),
    }

    documents = []
    figure_assets = []
    templates_and_decks = []
    file_checksums = []
    warnings_and_uncertainties = []
    corpus_chunks = []

    all_files = []
    if os.path.isdir(input_dir):
        for dp, dns, fns in os.walk(input_dir):
            dns[:] = sorted(d for d in dns if not d.startswith("."))
            for fn in sorted(fns):
                if fn.startswith("."):
                    continue
                fp = os.path.join(dp, fn)
                rel = os.path.relpath(fp, input_dir).replace("\\", "/")
                all_files.append((rel, fp))

    for rel, fp in all_files:
        sz = os.path.getsize(fp)
        ck = sha256_file(fp)
        file_checksums.append({"file": rel, "size_bytes": sz, "sha256": ck})

        # Skip case.json & task.md from scientific paper corpus (already parsed in case_brief)
        if rel in ("case.json", "task.md"):
            continue

        ext = os.path.splitext(rel)[1].lower()

        if ext in DECK_EXTS:
            deck_info = inspect_ooxml_deck(
                fp, rel, env_info.get("installed_fonts_all_lower", []), case_data=case_data
            )
            templates_and_decks.append(deck_info)
            for w in deck_info.get("warnings", []):
                warnings_and_uncertainties.append({"source": rel, "warning": w})
            # If starting deck, also add slide texts to documents metadata for traceability
            documents.append({
                "file": rel,
                "role": deck_info["role"],
                "backend": "ooxml-stdlib",
                "page_count": len(deck_info["slides"]),
                "line_count": sum(len(s.get("body_lines", [])) + 1 for s in deck_info["slides"]),
                "warnings": deck_info.get("warnings", []),
            })
            continue

        if ext in IMAGE_EXTS:
            w, h, fmt = read_image_dimensions(fp)
            low_res = bool(w is not None and h is not None and (w < min_w or h < min_h))
            asset = {
                "asset_id": rel,
                "source_file": rel,
                "source_locator": rel,
                "abs_path": os.path.abspath(fp),
                "width_px": w,
                "height_px": h,
                "format": fmt,
                "low_res_warning": low_res,
                "status": "low_res_warning" if low_res else ("verified_asset" if (w or fmt == "SVG") else "unreadable_image"),
            }
            figure_assets.append(asset)
            if low_res:
                warnings_and_uncertainties.append({
                    "source": rel,
                    "warning": f"[LOW_RES_FIGURE] Standalone image {rel} ({w}x{h}px) is below {min_w}x{min_h}px",
                })
            elif asset["status"] == "unreadable_image":
                warnings_and_uncertainties.append({
                    "source": rel,
                    "warning": f"[UNREADABLE_IMAGE] Could not determine dimensions for {rel}",
                })
            continue

        if ext == ".pdf":
            pages, backend, pdf_warns, ext_imgs = extract_pdf_document(
                fp, rel, work_dir,
                extract_images=args.extract_pdf_images,
                render_pages=args.render_pdf_pages,
                max_pages=args.max_pdf_pages,
                min_w=min_w,
                min_h=min_h,
            )
            figure_assets.extend(ext_imgs)
            units = [{"page": p["page"], "lines": p["text"].splitlines()} for p in pages]
            garble_locs = index_text_units(units, rel, index_acc, pdf_warns)
            corpus_chunks.append("\n".join(p["text"] for p in pages))
            for w in pdf_warns:
                warnings_and_uncertainties.append({"source": rel, "warning": w})
            documents.append({
                "file": rel,
                "role": "paper_source",
                "backend": backend,
                "page_count": len(pages),
                "line_count": sum(len(u["lines"]) for u in units),
                "garble_locators": garble_locs,
                "warnings": pdf_warns,
            })
            continue

        if ext == ".docx":
            doc_warns = []
            lines, d_tables, backend = extract_docx_lines(fp)
            units = [{"page": None, "lines": lines}]
            garble_locs = index_text_units(units, rel, index_acc, doc_warns)
            for dt in d_tables:
                tid = f"Table {dt['table_idx']}"
                norm_id = f"table:{dt['table_idx']}"
                if norm_id not in index_acc["_table_map"]:
                    entry = {
                        "table_id": tid,
                        "norm_id": norm_id,
                        "caption": f"Extracted from {rel}",
                        "locator": f"{rel}:table{dt['table_idx']}",
                        "headers": dt["headers"],
                        "rows": dt["rows"][:30],
                    }
                    index_acc["_table_map"][norm_id] = entry
                    index_acc["tables"].append(entry)
            corpus_chunks.append("\n".join(lines))
            documents.append({
                "file": rel,
                "role": "paper_source",
                "backend": backend,
                "page_count": None,
                "line_count": len(lines),
                "garble_locators": garble_locs,
                "warnings": doc_warns,
            })
            continue

        if ext in PAPER_EXTS:
            doc_warns = []
            txt, enc = safe_read_text(fp)
            lines = strip_markup_lines(txt, ext)
            units = [{"page": None, "lines": lines}]
            garble_locs = index_text_units(units, rel, index_acc, doc_warns)
            corpus_chunks.append("\n".join(lines))
            for w in doc_warns:
                warnings_and_uncertainties.append({"source": rel, "warning": w})
            documents.append({
                "file": rel,
                "role": "paper_source",
                "backend": f"text:{enc}",
                "page_count": None,
                "line_count": len(lines),
                "garble_locators": garble_locs,
                "warnings": doc_warns,
            })
            continue

        if ext in (".csv", ".tsv"):
            txt, enc = safe_read_text(fp)
            delim = "\t" if ext == ".tsv" else ","
            rows = list(csv.reader(txt.splitlines(), delimiter=delim))
            headers = rows[0] if rows else []
            data_rows = rows[1:] if len(rows) > 1 else []
            t_idx = len(index_acc["tables"]) + 1
            entry = {
                "table_id": f"Table {t_idx} ({os.path.basename(rel)})",
                "norm_id": f"table:{t_idx}",
                "caption": f"Tabular data file {rel}",
                "locator": f"{rel}:L1",
                "headers": headers,
                "rows": data_rows[:50],
            }
            index_acc["tables"].append(entry)
            units = [{"page": None, "lines": txt.splitlines()[:500]}]
            index_text_units(units, rel, index_acc, [])
            corpus_chunks.append(txt[:50000])
            documents.append({
                "file": rel,
                "role": "tabular_data",
                "backend": f"csv:{enc}",
                "page_count": None,
                "line_count": len(rows),
                "warnings": [],
            })
            continue

        if ext in (".json", ".jsonl"):
            txt, enc = safe_read_text(fp)
            units = [{"page": None, "lines": txt.splitlines()[:1000]}]
            index_text_units(units, rel, index_acc, [])
            corpus_chunks.append(txt[:50000])
            documents.append({
                "file": rel,
                "role": "structured_data",
                "backend": f"json:{enc}",
                "page_count": None,
                "line_count": len(txt.splitlines()),
                "warnings": [],
            })
            continue

    # Link figures to available visual assets
    match_figures_to_assets(index_acc["figures"], figure_assets)
    for fig in index_acc["figures"]:
        if fig["image_status"] == "missing_image_asset":
            warnings_and_uncertainties.append({
                "source": fig["locator"],
                "warning": f"[FIGURE_UNAVAILABLE_PLACEHOLDER] {fig['fig_id']} referenced in text but no standalone or PDF-extracted image asset matched.",
            })

    # Re-detect language from combined source corpus if task_text was empty
    full_corpus = "\n".join(corpus_chunks)
    if not task_text.strip() and full_corpus:
        constraints["language"] = detect_language(full_corpus[:10000])

    # Identify primary template & starting deck
    primary_template = next((d["abs_path"] for d in templates_and_decks if d["role"] == "template"), None)
    primary_starting_deck = next((d["abs_path"] for d in templates_and_decks if d["role"] == "starting_deck"), None)

    case_brief = {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "input_dir": input_dir,
        "case_id": case_id,
        "case_json_present": case_json_present,
        "output_contract": output_contract,
        "required_output_keys": req_keys,
        "expected_output_files": exp_files,
        "constraints": constraints,
        "primary_template_path": primary_template,
        "primary_starting_deck_path": primary_starting_deck,
        "task_md_excerpt": task_text[:2000],
        "raw_case_metadata": case_data,
        "environment": {
            k: v for k, v in env_info.items() if k != "installed_fonts_all_lower"
        },
    }

    talk_index = {
        "schema_version": "1.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "case_id": case_id,
        "input_dir": input_dir,
        "file_checksums": file_checksums,
        "documents": documents,
        "narrative_skeleton": index_acc["narrative_skeleton"],
        "figures": index_acc["figures"],
        "tables": index_acc["tables"],
        "equations": index_acc["equations"],
        "numbers_metrics": index_acc["numbers_metrics"],
        "numeric_lookup": {
            "raw_tokens": sorted(index_acc["_num_raw_set"]),
            "numeric_strings": sorted(index_acc["_num_val_set"]),
        },
        "citations": index_acc["citations"],
        "limitations_caveats": index_acc["limitations_caveats"],
        "figure_assets": figure_assets,
        "templates_and_decks": templates_and_decks,
        "warnings_and_uncertainties": warnings_and_uncertainties,
        "corpus_excerpt_stats": {
            "total_chars": len(full_corpus),
            "detected_source_language": detect_language(full_corpus[:10000]) if full_corpus else constraints["language"],
            "document_count": len(documents),
            "figure_count": len(index_acc["figures"]),
            "table_count": len(index_acc["tables"]),
            "equation_count": len(index_acc["equations"]),
            "number_anchor_count": len(index_acc["numbers_metrics"]),
            "limitation_sentence_count": len(index_acc["limitations_caveats"]),
        },
    }

    brief_path = os.path.join(work_dir, "case_brief.json")
    index_path = os.path.join(work_dir, "talk_index.json")
    with open(brief_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(case_brief, f, indent=2, ensure_ascii=False)
    with open(index_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(talk_index, f, indent=2, ensure_ascii=False)

    print(
        f"[OK] talk_source_intake completed | case_id={case_id} | "
        f"docs={len(documents)} figs={len(index_acc['figures'])} tables={len(index_acc['tables'])} "
        f"nums={len(index_acc['numbers_metrics'])} limits={len(index_acc['limitations_caveats'])} "
        f"decks={len(templates_and_decks)} warnings={len(warnings_and_uncertainties)}"
    )
    print(f"     -> {brief_path}")
    print(f"     -> {index_path}")


if __name__ == "__main__":
    main()
