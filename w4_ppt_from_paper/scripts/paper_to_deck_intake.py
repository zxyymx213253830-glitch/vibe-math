#!/usr/bin/env python3
"""Script 1: Deterministic Paper, Case & Template Intake for Paper-to-Academic-PPTX.

Reads /input/case.json, /input/task.md, source paper files (.pdf, .tex, .md, .txt,
.xml, .json), standalone figures, and any organizer-provided .pptx template or
starting deck. Builds:
  - /app/work/paper_deck_index.json  (structured sections, tables, figures, equations,
    quantitative metrics inventory, limitations, extracted figure crops, exact locators)
  - /app/work/case_brief.json        (verbatim case_id, output_contract requirements,
    audience/duration/slide-count constraints, PPTX template/starting-deck profile,
    font audit, and detected edge-case flags)

Python 3.8+ stdlib baseline; accelerates automatically when pymupdf, pdfplumber,
pypdf, pdftotext, tesseract, PIL, or fc-list are available.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import OrderedDict
from datetime import datetime, timezone

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
RESOURCES_DIR = os.path.normpath(os.path.join(SCRIPT_DIR, "..", "resources"))

EMU_PER_INCH = 914400.0

XML_NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}

SCHEMATIC_KEYWORDS = (
    "overview", "architecture", "framework", "pipeline", "workflow", "schematic",
    "illustration", "diagram", "flowchart", "system design", "module", "block diagram",
    "conceptual", "overall", "structure of", "架构", "框架", "流程", "示意", "结构图", "原理图",
)

EMPIRICAL_KEYWORDS = (
    "accuracy", "loss", "curve", "ablation", "comparison", "throughput", "latency",
    "scaling", "error", "distribution", "benchmark", "roc", "auc", "psnr", "ssim",
    "f1", "bleu", "rouge", "perplexity", "speedup", "memory", "runtime", "convergence",
    "sensitivity", "trade-off", "tradeoff", "performance", "results on", "evaluation",
    "精度", "准确率", "损失", "曲线", "对比", "消融", "误差", "实验结果", "性能", "吞吐", "延迟", "收敛",
)

QUALITATIVE_KEYWORDS = (
    "qualitative", "case study", "visualization", "visual comparison", "example output",
    "sample", "heatmap", "attention map", "案例", "定性", "可视化", "示例",
)

LIMITATION_CUES = (
    "limitation", "limitations", "threat to validity", "threats to validity",
    "weakness", "drawback", "caveat", "future work", "fails when", "struggles with",
    "restricted to", "assumes that", "does not handle", "bound by", "bottleneck",
    "局限", "不足", "限制", "未来工作", "尚未解决", "边界条件", "失效", "前提假设",
)

PRIOR_WORK_CUES = (
    "prior work", "previous work", "existing method", "baseline", "et al.",
    "compared to", "compared with", "unlike", "whereas", "conventional",
    "state-of-the-art", "sota", "earlier studies", "literature",
    "已有方法", "现有方法", "前人", "基线", "传统方法", "先前研究",
)

SECTION_ROLE_RULES = [
    ("abstract", r"\babstract\b|摘\s*要"),
    ("introduction_motivation", r"\bintroduction\b|\bmotivation\b|\bbackground\b|引\s*言|背\s*景|研究背景"),
    ("related_work", r"\brelated\s+work\b|\bliterature\b|\bprior\s+work\b|相关工作|文献综述"),
    ("method", r"\bmethod|\bapproach\b|\bmethodology\b|\bframework\b|\barchitecture\b|\bmodel\b|\balgorithm\b|\bformulation\b|\bpreliminar|方\s*法|模型|算法|框架|系统设计|理论"),
    ("ablation_analysis", r"\bablation\b|\banalysis\b|\bsensitivity\b|\bcase\s+study\b|消融|敏感性|案例分析"),
    ("experiments_results", r"\bexperiment|\bresult|\bevaluation\b|\bbenchmark\b|\bempirical\b|\bsetup\b|实\s*验|结\s*果|评测|评估"),
    ("discussion_limitations", r"\bdiscussion\b|\blimitation|\bthreat|\bbroader\s+impact\b|\bethics\b|讨\s*论|局限|限制"),
    ("conclusion", r"\bconclusion|\bsummary\b|\bfuture\s+work\b|结\s*论|总\s*结|展望"),
    ("references", r"\breference|\bbibliography\b|参考文献"),
    ("appendix", r"\bappendix\b|\bsupplementary\b|附\s*录|补充材料"),
]

NUM_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"([+-]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?)"
    r"(\s*(?:%|pp|pct|ms|us|ns|s|sec|min|hr|h|Hz|kHz|MHz|GHz|KB|MB|GB|TB|"
    r"B|M|K|params|FLOPs|GFLOPs|TFLOPs|dB|mW|W|kW|V|mV|A|mA|nm|um|mm|cm|m|km|"
    r"K|C|deg|fps|FPS|tok/s|tokens/s|x|X|×|倍|个|项|类|层|步|页|秒|分钟))?"
    r"(?![A-Za-z0-9_])"
)

FIG_REF_RE = re.compile(
    r"(?:Figure|Fig\.?|图)\s*([S]?\d+[a-zA-Z]?(?:\.\d+)?)",
    re.IGNORECASE,
)
TAB_REF_RE = re.compile(
    r"(?:Table|Tab\.?|表)\s*([S]?\d+[a-zA-Z]?(?:\.\d+)?)",
    re.IGNORECASE,
)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json_safe(path):
    if not path or not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return json.load(f)


def detect_language(text):
    if not text:
        return "en"
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if cjk > 80 and cjk * 2.5 >= latin:
        return "zh"
    if cjk > 30 and latin > 80:
        return "mixed"
    return "en"


def detect_garbled_math(text):
    reasons = []
    if re.search(r"\(cid:\d+\)", text):
        reasons.append("cid_glyph_token")
    if "\ufffd" in text:
        reasons.append("unicode_replacement_char")
    if re.search(r"[\ue000-\uf8ff]", text):
        reasons.append("private_use_area_glyph")
    return reasons


def classify_section_role(heading):
    h = (heading or "").strip()
    for role, pat in SECTION_ROLE_RULES:
        if re.search(pat, h, re.IGNORECASE):
            return role
    return "body"


def classify_visual_type(caption):
    low = (caption or "").lower()
    sch = sum(1 for k in SCHEMATIC_KEYWORDS if k in low)
    emp = sum(1 for k in EMPIRICAL_KEYWORDS if k in low)
    qual = sum(1 for k in QUALITATIVE_KEYWORDS if k in low)
    if sch > 0 and sch >= emp:
        return "schematic_architecture"
    if emp > 0 and emp > sch:
        return "empirical_data"
    if qual > 0:
        return "qualitative_example"
    return "unclassified_visual"


def load_theme_resources():
    p = os.path.join(RESOURCES_DIR, "academic_deck_themes.json")
    return load_json_safe(p) or {}


def probe_installed_fonts():
    exe = shutil.which("fc-list")
    if not exe:
        return {"available": False, "tool": None, "families": []}
    try:
        proc = subprocess.run(
            [exe, ":", "family"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
        )
        if proc.returncode != 0:
            return {"available": False, "tool": exe, "families": [], "error": proc.stderr[:200]}
        fams = set()
        for line in proc.stdout.splitlines():
            for part in line.split(","):
                name = part.strip()
                if name:
                    fams.add(name)
        return {"available": True, "tool": exe, "families": sorted(fams)}
    except Exception as exc:
        return {"available": False, "tool": exe, "families": [], "error": str(exc)}


def resolve_font_audit(requested_fonts, font_probe, theme_res):
    fallback_map = theme_res.get("font_fallback_map", {})
    installed = set(font_probe.get("families", []))
    installed_lower = {f.lower(): f for f in installed}
    audit = {
        "fc_list_available": font_probe.get("available", False),
        "installed_count": len(installed),
        "requested_fonts": list(OrderedDict.fromkeys([f for f in requested_fonts if f])),
        "missing_fonts": [],
        "substitutions": {},
    }
    if not font_probe.get("available", False):
        return audit
    for font in audit["requested_fonts"]:
        if font.lower() in installed_lower:
            continue
        audit["missing_fonts"].append(font)
        chosen = None
        for cand in fallback_map.get(font, ["DejaVu Sans", "Liberation Sans", "Arial"]):
            if cand.lower() in installed_lower:
                chosen = installed_lower[cand.lower()]
                break
        if not chosen:
            for generic in ("DejaVu Sans", "Liberation Sans", "Noto Sans CJK SC", "Arial"):
                if generic.lower() in installed_lower:
                    chosen = installed_lower[generic.lower()]
                    break
        audit["substitutions"][font] = chosen or "DejaVu Sans"
    return audit


def inspect_pptx_file(path):
    """Pure-stdlib OOXML inspector for template or starting-deck .pptx/.potx files."""
    info = {
        "path": os.path.abspath(path),
        "filename": os.path.basename(path),
        "sha256": sha256_file(path),
        "valid_pptx": False,
        "role": "template",
        "canvas": {"width_emu": 12192000, "height_emu": 6858000, "width_in": 13.333, "height_in": 7.5, "aspect": "16:9"},
        "theme_colors": {},
        "theme_fonts": {},
        "layouts": [],
        "existing_slides": [],
        "footer_texts": [],
        "errors": [],
    }
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            if "ppt/presentation.xml" not in names:
                info["errors"].append("Missing ppt/presentation.xml")
                return info
            info["valid_pptx"] = True

            # Canvas dimensions
            pres_root = ET.fromstring(zf.read("ppt/presentation.xml"))
            sld_sz = pres_root.find("p:sldSz", XML_NS)
            if sld_sz is not None:
                cx = int(sld_sz.attrib.get("cx", "12192000"))
                cy = int(sld_sz.attrib.get("cy", "6858000"))
                w_in = round(cx / EMU_PER_INCH, 3)
                h_in = round(cy / EMU_PER_INCH, 3)
                ratio = cx / float(cy) if cy else 1.777
                aspect = "16:9" if abs(ratio - 16.0 / 9.0) < 0.08 else ("4:3" if abs(ratio - 4.0 / 3.0) < 0.08 else f"{w_in}:{h_in}")
                info["canvas"] = {"width_emu": cx, "height_emu": cy, "width_in": w_in, "height_in": h_in, "aspect": aspect}

            # Theme colors & fonts
            theme_files = sorted(n for n in names if n.startswith("ppt/theme/theme") and n.endswith(".xml"))
            if theme_files:
                t_root = ET.fromstring(zf.read(theme_files[0]))
                clr_scheme = t_root.find(".//a:clrScheme", XML_NS)
                if clr_scheme is not None:
                    for child in list(clr_scheme):
                        tag = child.tag.split("}")[-1]
                        srgb = child.find("a:srgbClr", XML_NS)
                        sys_clr = child.find("a:sysClr", XML_NS)
                        if srgb is not None and "val" in srgb.attrib:
                            info["theme_colors"][tag] = "#" + srgb.attrib["val"].upper()
                        elif sys_clr is not None and "lastClr" in sys_clr.attrib:
                            info["theme_colors"][tag] = "#" + sys_clr.attrib["lastClr"].upper()
                font_scheme = t_root.find(".//a:fontScheme", XML_NS)
                if font_scheme is not None:
                    for key, xp in (
                        ("major_latin", "a:majorFont/a:latin"),
                        ("minor_latin", "a:minorFont/a:latin"),
                        ("major_ea", "a:majorFont/a:ea"),
                        ("minor_ea", "a:minorFont/a:ea"),
                    ):
                        el = font_scheme.find(xp, XML_NS)
                        if el is not None and el.attrib.get("typeface"):
                            info["theme_fonts"][key] = el.attrib["typeface"]

            # Layouts & placeholders
            layout_files = sorted(
                (n for n in names if re.match(r"ppt/slideLayouts/slideLayout\d+\.xml$", n)),
                key=lambda s: int(re.search(r"(\d+)", os.path.basename(s)).group(1)),
            )
            for idx, lf in enumerate(layout_files):
                l_root = ET.fromstring(zf.read(lf))
                c_sld = l_root.find("p:cSld", XML_NS)
                lname = c_sld.attrib.get("name", f"Layout {idx + 1}") if c_sld is not None else f"Layout {idx + 1}"
                phs = []
                for sp in l_root.findall(".//p:sp", XML_NS):
                    ph = sp.find(".//p:nvPr/p:ph", XML_NS)
                    if ph is not None:
                        ph_type = ph.attrib.get("type", "body")
                        ph_idx = ph.attrib.get("idx", "")
                        xfrm = sp.find(".//p:spPr/a:xfrm", XML_NS)
                        bbox = None
                        if xfrm is not None:
                            off = xfrm.find("a:off", XML_NS)
                            ext = xfrm.find("a:ext", XML_NS)
                            if off is not None and ext is not None:
                                bbox = {
                                    "x_in": round(int(off.attrib.get("x", "0")) / EMU_PER_INCH, 3),
                                    "y_in": round(int(off.attrib.get("y", "0")) / EMU_PER_INCH, 3),
                                    "w_in": round(int(ext.attrib.get("cx", "0")) / EMU_PER_INCH, 3),
                                    "h_in": round(int(ext.attrib.get("cy", "0")) / EMU_PER_INCH, 3),
                                }
                        phs.append({"type": ph_type, "idx": ph_idx, "bbox": bbox})
                    # Capture static footer text on layout
                    c_nv = sp.find(".//p:cNvPr", XML_NS)
                    sp_name = (c_nv.attrib.get("name", "") if c_nv is not None else "").lower()
                    if "footer" in sp_name or (ph is not None and ph.attrib.get("type") == "ftr"):
                        txt = "".join(t.text or "" for t in sp.findall(".//a:t", XML_NS)).strip()
                        if txt and txt not in info["footer_texts"]:
                            info["footer_texts"].append(txt)
                info["layouts"].append({"index": idx, "part": lf, "name": lname, "placeholders": phs})

            # Also check slideMaster footers
            for mf in sorted(n for n in names if re.match(r"ppt/slideMasters/slideMaster\d+\.xml$", n)):
                m_root = ET.fromstring(zf.read(mf))
                for sp in m_root.findall(".//p:sp", XML_NS):
                    ph = sp.find(".//p:nvPr/p:ph", XML_NS)
                    c_nv = sp.find(".//p:cNvPr", XML_NS)
                    sp_name = (c_nv.attrib.get("name", "") if c_nv is not None else "").lower()
                    if "footer" in sp_name or (ph is not None and ph.attrib.get("type") == "ftr"):
                        txt = "".join(t.text or "" for t in sp.findall(".//a:t", XML_NS)).strip()
                        if txt and txt not in info["footer_texts"]:
                            info["footer_texts"].append(txt)

            # Existing slides
            slide_files = sorted(
                (n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                key=lambda s: int(re.search(r"(\d+)", os.path.basename(s)).group(1)),
            )
            non_empty_slides = 0
            for s_idx, sf in enumerate(slide_files, start=1):
                s_root = ET.fromstring(zf.read(sf))
                texts = []
                title_guess = ""
                for sp in s_root.findall(".//p:sp", XML_NS):
                    ph = sp.find(".//p:nvPr/p:ph", XML_NS)
                    t = " ".join("".join(r.text or "" for r in p.findall(".//a:t", XML_NS)).strip()
                                 for p in sp.findall(".//a:p", XML_NS)).strip()
                    if t:
                        texts.append(t)
                        if not title_guess and ph is not None and ph.attrib.get("type") in ("title", "ctrTitle"):
                            title_guess = t
                if not title_guess and texts:
                    title_guess = texts[0][:100]
                full_text = "\n".join(texts)
                if len(full_text) >= 25:
                    non_empty_slides += 1
                # Notes if present
                notes_part = f"ppt/notesSlides/notesSlide{s_idx}.xml"
                notes_text = ""
                if notes_part in names:
                    n_root = ET.fromstring(zf.read(notes_part))
                    notes_text = "\n".join(
                        "".join(r.text or "" for r in p.findall(".//a:t", XML_NS)).strip()
                        for p in n_root.findall(".//a:p", XML_NS)
                    ).strip()
                info["existing_slides"].append({
                    "slide_num": s_idx,
                    "part": sf,
                    "title": title_guess,
                    "char_count": len(full_text),
                    "text_preview": full_text[:280],
                    "has_notes": bool(notes_text),
                    "shape_count": len(s_root.findall(".//p:sp", XML_NS)) + len(s_root.findall(".//p:pic", XML_NS)) + len(s_root.findall(".//p:graphicFrame", XML_NS)),
                })

            fname_low = os.path.basename(path).lower()
            if non_empty_slides >= 3 or any(k in fname_low for k in ("start", "draft", "deck", "existing", "initial")):
                info["role"] = "starting_deck"
            else:
                info["role"] = "template"
    except Exception as exc:
        info["errors"].append(f"Failed inspecting PPTX: {exc}")
    return info


def extract_pdf_pages(pdf_path, work_dir, extract_figures=True, max_pages=80):
    """Multi-backend PDF text & figure extractor: pymupdf -> pdfplumber -> pypdf -> pdftotext (+ tesseract OCR)."""
    result = {
        "backend": "none",
        "page_count": 0,
        "encrypted": False,
        "low_text_pages": [],
        "ocr_pages": [],
        "pages": [],
        "extracted_images": [],
        "warnings": [],
    }
    fig_dir = os.path.join(work_dir, "extracted_figures")

    # 1. Try pymupdf (fitz)
    pymupdf_mod = None
    try:
        import pymupdf as pymupdf_mod  # type: ignore
    except ImportError:
        try:
            import fitz as pymupdf_mod  # type: ignore
        except ImportError:
            pymupdf_mod = None

    if pymupdf_mod is not None:
        try:
            doc = pymupdf_mod.open(pdf_path)
            if getattr(doc, "needs_pass", False):
                result["backend"] = "pymupdf"
                result["encrypted"] = True
                result["warnings"].append("PDF_ENCRYPTED: password required to open PDF.")
                doc.close()
                return result
            result["backend"] = "pymupdf"
            total = len(doc)
            result["page_count"] = total
            if extract_figures:
                os.makedirs(fig_dir, exist_ok=True)
            seen_xrefs = set()
            for p_idx in range(min(total, max_pages)):
                page = doc[p_idx]
                p_num = p_idx + 1
                text = page.get_text("text") or ""
                if len(text.strip()) < 40:
                    result["low_text_pages"].append(p_num)
                blocks = []
                for b in page.get_text("blocks") or []:
                    if len(b) >= 5 and isinstance(b[4], str) and b[4].strip():
                        blocks.append({"bbox": [round(float(v), 1) for v in b[:4]], "text": b[4].strip()})
                result["pages"].append({"page": p_num, "text": text, "blocks": blocks})

                # Extract embedded raster images
                if extract_figures:
                    page_imgs = page.get_images(full=True) or []
                    img_counter = 0
                    for img_info in page_imgs:
                        xref = img_info[0]
                        if xref in seen_xrefs:
                            continue
                        seen_xrefs.add(xref)
                        try:
                            base = doc.extract_image(xref)
                            w = int(base.get("width", 0))
                            h = int(base.get("height", 0))
                            ext = base.get("ext", "png").lower()
                            if w < 140 or h < 100 or ext not in ("png", "jpg", "jpeg"):
                                continue
                            img_counter += 1
                            out_name = f"pdf_p{p_num:02d}_img{img_counter:02d}.{ext}"
                            out_path = os.path.join(fig_dir, out_name)
                            with open(out_path, "wb") as img_f:
                                img_f.write(base["image"])
                            result["extracted_images"].append({
                                "page": p_num,
                                "path": os.path.abspath(out_path),
                                "filename": out_name,
                                "width_px": w,
                                "height_px": h,
                                "method": "pymupdf_embedded_raster",
                            })
                        except Exception:
                            continue

                    # Vector-figure crop fallback: if a Figure caption exists on this page but no embedded raster
                    if img_counter == 0:
                        cap_blocks = [
                            bl for bl in blocks
                            if re.match(r"^\s*(?:Figure|Fig\.?|图)\s*[S]?\d+", bl["text"], re.IGNORECASE)
                        ]
                        for c_idx, cb in enumerate(cap_blocks, start=1):
                            try:
                                bx0, by0, bx1, by1 = cb["bbox"]
                                rect = page.rect
                                # Crop region above the caption (typical academic figure placement)
                                top_y = max(rect.y0 + 25.0, by0 - rect.height * 0.42)
                                bot_y = min(rect.y1 - 20.0, by1 + 6.0)
                                if by0 - top_y < 60.0:
                                    # Caption may be above the figure
                                    top_y = max(rect.y0 + 25.0, by0 - 4.0)
                                    bot_y = min(rect.y1 - 25.0, by1 + rect.height * 0.38)
                                clip = pymupdf_mod.Rect(rect.x0 + 24.0, top_y, rect.x1 - 24.0, bot_y)
                                if clip.width > 120 and clip.height > 80:
                                    pix = page.get_pixmap(clip=clip, dpi=150)
                                    out_name = f"pdf_p{p_num:02d}_figcrop{c_idx:02d}.png"
                                    out_path = os.path.join(fig_dir, out_name)
                                    pix.save(out_path)
                                    m_id = FIG_REF_RE.search(cb["text"])
                                    result["extracted_images"].append({
                                        "page": p_num,
                                        "path": os.path.abspath(out_path),
                                        "filename": out_name,
                                        "width_px": pix.width,
                                        "height_px": pix.height,
                                        "method": "pymupdf_caption_region_crop",
                                        "matched_figure_num": m_id.group(1) if m_id else None,
                                    })
                            except Exception:
                                continue

            # Optional Tesseract OCR fallback on low-text pages
            tess = shutil.which("tesseract")
            if result["low_text_pages"] and tess:
                for p_num in result["low_text_pages"]:
                    try:
                        page = doc[p_num - 1]
                        pix = page.get_pixmap(dpi=200)
                        tmp_png = os.path.join(work_dir, f"_ocr_p{p_num}.png")
                        pix.save(tmp_png)
                        proc = subprocess.run(
                            [tess, tmp_png, "stdout"],
                            capture_output=True,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                            timeout=25,
                        )
                        if os.path.isfile(tmp_png):
                            os.remove(tmp_png)
                        if proc.returncode == 0 and len(proc.stdout.strip()) > 30:
                            result["pages"][p_num - 1]["text"] = proc.stdout
                            result["ocr_pages"].append(p_num)
                    except Exception:
                        continue
            doc.close()
            return result
        except Exception as exc:
            result["warnings"].append(f"pymupdf failed: {exc}")

    # 2. Try pdfplumber
    try:
        import pdfplumber  # type: ignore
        with pdfplumber.open(pdf_path) as pdf:
            result["backend"] = "pdfplumber"
            result["page_count"] = len(pdf.pages)
            for idx, page in enumerate(pdf.pages[:max_pages], start=1):
                txt = page.extract_text() or ""
                if len(txt.strip()) < 40:
                    result["low_text_pages"].append(idx)
                result["pages"].append({"page": idx, "text": txt, "blocks": []})
        return result
    except ImportError:
        pass
    except Exception as exc:
        if "password" in str(exc).lower() or "encrypt" in str(exc).lower():
            result["backend"] = "pdfplumber"
            result["encrypted"] = True
            result["warnings"].append("PDF_ENCRYPTED: password required.")
            return result
        result["warnings"].append(f"pdfplumber failed: {exc}")

    # 3. Try pypdf / PyPDF2
    pypdf_cls = None
    try:
        from pypdf import PdfReader as pypdf_cls  # type: ignore
    except ImportError:
        try:
            from PyPDF2 import PdfReader as pypdf_cls  # type: ignore
        except ImportError:
            pypdf_cls = None

    if pypdf_cls is not None:
        try:
            reader = pypdf_cls(pdf_path)
            if getattr(reader, "is_encrypted", False):
                try:
                    ok = reader.decrypt("")
                    if not ok:
                        result["backend"] = "pypdf"
                        result["encrypted"] = True
                        result["warnings"].append("PDF_ENCRYPTED: encrypted PDF could not be decrypted.")
                        return result
                except Exception:
                    result["backend"] = "pypdf"
                    result["encrypted"] = True
                    result["warnings"].append("PDF_ENCRYPTED: encrypted PDF.")
                    return result
            result["backend"] = "pypdf"
            result["page_count"] = len(reader.pages)
            for idx, page in enumerate(reader.pages[:max_pages], start=1):
                txt = page.extract_text() or ""
                if len(txt.strip()) < 40:
                    result["low_text_pages"].append(idx)
                result["pages"].append({"page": idx, "text": txt, "blocks": []})
            return result
        except Exception as exc:
            result["warnings"].append(f"pypdf failed: {exc}")

    # 4. Try pdftotext CLI
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        try:
            proc = subprocess.run(
                [pdftotext, pdf_path, "-"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            if proc.returncode == 0:
                result["backend"] = "pdftotext"
                raw_pages = proc.stdout.split("\f")
                if raw_pages and not raw_pages[-1].strip():
                    raw_pages = raw_pages[:-1]
                result["page_count"] = len(raw_pages)
                for idx, txt in enumerate(raw_pages[:max_pages], start=1):
                    if len(txt.strip()) < 40:
                        result["low_text_pages"].append(idx)
                    result["pages"].append({"page": idx, "text": txt, "blocks": []})
                return result
            if "password" in proc.stderr.lower() or "encrypt" in proc.stderr.lower():
                result["encrypted"] = True
                result["warnings"].append("PDF_ENCRYPTED via pdftotext.")
        except Exception as exc:
            result["warnings"].append(f"pdftotext failed: {exc}")

    result["warnings"].append("No PDF extraction backend succeeded.")
    return result


def parse_markdown_tables(lines, page_num, section_id):
    """Extract GitHub-flavored markdown tables with headers, rows, units, and locators."""
    tables = []
    i = 0
    t_counter = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("|") and line.endswith("|") and i + 1 < len(lines):
            sep = lines[i + 1].strip()
            if re.match(r"^\|[\s:\-\|]+\|$", sep):
                # Check preceding 2 lines for Table caption
                caption = ""
                table_id = None
                for back in (1, 2):
                    if i - back >= 0:
                        cand = lines[i - back].strip().strip("*# ")
                        m = TAB_REF_RE.search(cand)
                        if m:
                            table_id = f"Table {m.group(1)}"
                            caption = cand
                            break
                headers = [c.strip() for c in line.strip("|").split("|")]
                rows = []
                j = i + 2
                while j < len(lines) and lines[j].strip().startswith("|") and lines[j].strip().endswith("|"):
                    row = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                    rows.append(row)
                    j += 1
                t_counter += 1
                if not table_id:
                    table_id = f"Table {t_counter}"
                raw_block = "\n".join(lines[i:j])
                tables.append({
                    "table_id": table_id,
                    "canonical_id": table_id.lower().replace(" ", "_"),
                    "caption": caption or f"{table_id} (in {section_id})",
                    "page": page_num,
                    "line_start": i + 1,
                    "section_id": section_id,
                    "headers": headers,
                    "rows": rows,
                    "units_detected": sorted(set(m.group(2).strip() for m in NUM_UNIT_RE.finditer(raw_block) if m.group(2))),
                    "raw_text": raw_block[:2500],
                })
                i = j
                continue
        i += 1
    return tables


def parse_latex_source(raw_text, source_file):
    """Parse a LaTeX paper source into structured sections, tables, figures, equations."""
    # Remove unescaped comments
    cleaned_lines = []
    for ln in raw_text.splitlines():
        cleaned = re.sub(r"(?<!\\)%.*$", "", ln)
        cleaned_lines.append(cleaned)
    text = "\n".join(cleaned_lines)

    title_m = re.search(r"\\title(?:\[[^\]]*\])?\{(.*?)\}", text, re.S)
    author_m = re.search(r"\\author\{(.*?)\}", text, re.S)
    title = re.sub(r"\s+", " ", re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", "", title_m.group(1))).strip() if title_m else ""
    authors = re.sub(r"\s+", " ", re.sub(r"\\and", ", ", re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", "", author_m.group(1)))).strip() if author_m else ""

    # Convert to pseudo-markdown lines for unified section/paragraph parsing while extracting TeX tables/figs/eqs
    pseudo_lines = []
    if title:
        pseudo_lines.append(f"# {title}")
    if authors:
        pseudo_lines.append(f"Authors: {authors}")

    abs_m = re.search(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", text, re.S)
    if abs_m:
        pseudo_lines.append("## Abstract")
        pseudo_lines.append(re.sub(r"\s+", " ", abs_m.group(1)).strip())

    # Replace \section / \subsection with markdown headings
    body = text
    doc_m = re.search(r"\\begin\{document\}(.*?)\\end\{document\}", text, re.S)
    if doc_m:
        body = doc_m.group(1)
    body = re.sub(r"\\begin\{abstract\}.*?\\end\{abstract\}", "", body, flags=re.S)

    tex_tables = []
    for idx, m in enumerate(re.finditer(r"\\begin\{table\*?\}(.*?)\\end\{table\*?\}", body, re.S), start=1):
        blk = m.group(1)
        cap_m = re.search(r"\\caption(?:\[[^\]]*\])?\{(.*?)\}", blk, re.S)
        cap = re.sub(r"\s+", " ", cap_m.group(1)).strip() if cap_m else f"Table {idx}"
        tab_m = re.search(r"\\begin\{tabular\}\{[^}]*\}(.*?)\\end\{tabular\}", blk, re.S)
        headers, rows = [], []
        if tab_m:
            raw_rows = [r.strip() for r in re.split(r"\\\\", tab_m.group(1)) if r.strip()]
            parsed = []
            for rr in raw_rows:
                rr_clean = re.sub(r"\\(?:toprule|midrule|bottomrule|hline|cline\{[^}]*\})", "", rr).strip()
                if not rr_clean or "&" not in rr_clean:
                    continue
                cells = [re.sub(r"\\textbf\{([^}]*)\}", r"\1", c).strip() for c in rr_clean.split("&")]
                parsed.append(cells)
            if parsed:
                headers = parsed[0]
                rows = parsed[1:]
        tex_tables.append({
            "table_id": f"Table {idx}",
            "canonical_id": f"table_{idx}",
            "caption": cap,
            "page": 1,
            "line_start": text[:m.start()].count("\n") + 1,
            "section_id": "sec_tex",
            "headers": headers,
            "rows": rows,
            "units_detected": sorted(set(u.group(2).strip() for u in NUM_UNIT_RE.finditer(blk) if u.group(2))),
            "raw_text": blk[:2000],
        })

    tex_figures = []
    for idx, m in enumerate(re.finditer(r"\\begin\{figure\*?\}(.*?)\\end\{figure\*?\}", body, re.S), start=1):
        blk = m.group(1)
        cap_m = re.search(r"\\caption(?:\[[^\]]*\])?\{(.*?)\}", blk, re.S)
        inc_m = re.search(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}", blk)
        cap = re.sub(r"\s+", " ", cap_m.group(1)).strip() if cap_m else f"Figure {idx}"
        tex_figures.append({
            "figure_id": f"Figure {idx}",
            "canonical_id": f"figure_{idx}",
            "caption": cap,
            "page": 1,
            "section_id": "sec_tex",
            "visual_type": classify_visual_type(cap),
            "referenced_asset": inc_m.group(1).strip() if inc_m else None,
            "extracted_image_path": None,
            "width_px": None,
            "height_px": None,
            "extraction_method": "latex_figure_env",
        })

    tex_equations = []
    for idx, m in enumerate(re.finditer(r"\\begin\{(equation|align)\*?\}(.*?)\\end\{\1\*?\}", body, re.S), start=1):
        eq_txt = re.sub(r"\s+", " ", m.group(2)).strip()
        lbl_m = re.search(r"\\label\{([^}]+)\}", eq_txt)
        tex_equations.append({
            "eq_id": f"Eq. {idx}",
            "label": lbl_m.group(1) if lbl_m else "",
            "page": 1,
            "section_id": "sec_tex",
            "text": eq_txt,
            "garbled": False,
        })

    # Convert sections
    body_md = re.sub(r"\\section\*?\{([^}]+)\}", r"\n## \1\n", body)
    body_md = re.sub(r"\\subsection\*?\{([^}]+)\}", r"\n### \1\n", body_md)
    body_md = re.sub(r"\\begin\{(?:table|figure)\*?\}.*?\\end\{(?:table|figure)\*?\}", "\n", body_md, flags=re.S)
    body_md = re.sub(r"\\textbf\{([^}]*)\}", r"\1", body_md)
    body_md = re.sub(r"\\emph\{([^}]*)\}", r"\1", body_md)
    pseudo_lines.extend(body_md.splitlines())
    return {
        "title": title,
        "authors": authors,
        "text": "\n".join(pseudo_lines),
        "tables": tex_tables,
        "figures": tex_figures,
        "equations": tex_equations,
    }


def parse_structured_pages_to_index(pages, source_file, pre_tables=None, pre_figures=None, pre_equations=None, extracted_images=None, standalone_images=None):
    """Turn page-wise text (from PDF, MD, TXT, LaTeX, or XML) into indexed sections, tables, figures, metrics, limitations."""
    sections = []
    tables = list(pre_tables or [])
    figures = list(pre_figures or [])
    equations = list(pre_equations or [])
    metrics_inventory = []
    limitations = []
    citations = set()
    garbled_hits = []

    sec_counter = 0
    para_counter = 0
    current_sec = {
        "section_id": "sec_00_preamble",
        "heading": "Title & Front Matter",
        "level": 1,
        "page_start": 1,
        "page_end": 1,
        "line_start": 1,
        "role": "preamble",
        "paragraphs": [],
    }
    sections.append(current_sec)

    heading_patterns = [
        re.compile(r"^(#{1,4})\s+(.+?)\s*$"),
        re.compile(r"^(\d+(?:\.\d+){0,2})\.?\s+([A-Z][A-Za-z0-9\-\s,:;&/()]{2,80})$"),
        re.compile(r"^(Abstract|Introduction|Background|Related Work|Methodology|Method|Methods|Approach|Experiments|Experimental Setup|Results|Evaluation|Ablation Study|Discussion|Limitations|Conclusion|Conclusions|References|Appendix)\s*$", re.IGNORECASE),
        re.compile(r"^(第?[一二三四五六七八九十\d]+[章节部分、.\s]+[\u4e00-\u9fffA-Za-z0-9\s\-:：]{2,40}|摘\s*要|引\s*言|相关工作|方法|模型|实验|实验结果|讨论|局限性|结论|参考文献)\s*$"),
    ]

    full_lines_all = []
    title_candidate = ""
    authors_candidate = ""

    for page_obj in pages:
        p_num = int(page_obj["page"])
        p_text = page_obj.get("text", "")
        lines = p_text.splitlines()
        full_lines_all.extend(lines)

        # Extract markdown tables if present
        md_tabs = parse_markdown_tables(lines, p_num, current_sec["section_id"])
        existing_tids = {t["table_id"].lower() for t in tables}
        for mt in md_tabs:
            if mt["table_id"].lower() not in existing_tids:
                tables.append(mt)
                existing_tids.add(mt["table_id"].lower())

        # Scan for Figure / Table captions & display equations in plain/PDF text
        existing_fids = {f["figure_id"].lower() for f in figures}
        for l_idx, raw_ln in enumerate(lines):
            s = raw_ln.strip()
            if not s:
                continue
            # Figure caption line
            fm = re.match(r"^(?:Figure|Fig\.?|图)\s*([S]?\d+[a-zA-Z]?(?:\.\d+)?)\s*[:.：\-—]?\s*(.+)$", s, re.IGNORECASE)
            if fm and len(fm.group(2).strip()) >= 8:
                fid = f"Figure {fm.group(1)}"
                if fid.lower() not in existing_fids:
                    cap_txt = fm.group(2).strip()
                    # Append continuation line if caption wraps
                    if l_idx + 1 < len(lines) and lines[l_idx + 1].strip() and not re.match(r"^(?:Figure|Fig\.?|Table|Tab\.?|#|\d+\.)", lines[l_idx + 1].strip(), re.IGNORECASE):
                        nxt = lines[l_idx + 1].strip()
                        if len(nxt) < 120 and not nxt.startswith("|"):
                            cap_txt = (cap_txt + " " + nxt).strip()
                    figures.append({
                        "figure_id": fid,
                        "canonical_id": fid.lower().replace(" ", "_"),
                        "caption": cap_txt,
                        "page": p_num,
                        "section_id": current_sec["section_id"],
                        "visual_type": classify_visual_type(cap_txt),
                        "extracted_image_path": None,
                        "width_px": None,
                        "height_px": None,
                        "extraction_method": "caption_scan",
                    })
                    existing_fids.add(fid.lower())

            # Table caption line (when not already parsed as markdown table)
            tm = re.match(r"^(?:Table|Tab\.?|表)\s*([S]?\d+[a-zA-Z]?(?:\.\d+)?)\s*[:.：\-—]?\s*(.+)$", s, re.IGNORECASE)
            if tm and len(tm.group(2).strip()) >= 6:
                tid = f"Table {tm.group(1)}"
                if tid.lower() not in existing_tids:
                    # Capture up to 10 following non-empty lines as raw table text preview
                    block_lines = [s]
                    for k in range(l_idx + 1, min(len(lines), l_idx + 12)):
                        nxt = lines[k].strip()
                        if not nxt and len(block_lines) > 2:
                            break
                        if nxt:
                            block_lines.append(nxt)
                    raw_blk = "\n".join(block_lines)
                    # Attempt lightweight whitespace-column parsing for PDF tables
                    headers, rows = [], []
                    for bl in block_lines[1:]:
                        parts = [c.strip() for c in re.split(r"\s{2,}|\t", bl) if c.strip()]
                        if len(parts) >= 2:
                            if not headers:
                                headers = parts
                            else:
                                rows.append(parts)
                    tables.append({
                        "table_id": tid,
                        "canonical_id": tid.lower().replace(" ", "_"),
                        "caption": tm.group(2).strip(),
                        "page": p_num,
                        "line_start": l_idx + 1,
                        "section_id": current_sec["section_id"],
                        "headers": headers,
                        "rows": rows,
                        "units_detected": sorted(set(u.group(2).strip() for u in NUM_UNIT_RE.finditer(raw_blk) if u.group(2))),
                        "raw_text": raw_blk[:2500],
                    })
                    existing_tids.add(tid.lower())

            # Display equations ($$...$$ or numbered (1) formula line)
            if (s.startswith("$$") and s.endswith("$$") and len(s) > 6) or (
                "=" in s and re.search(r"\(\d+\)\s*$", s) and len(s) < 180
            ):
                eq_idx = len(equations) + 1
                equations.append({
                    "eq_id": f"Eq. {eq_idx}",
                    "label": "",
                    "page": p_num,
                    "section_id": current_sec["section_id"],
                    "text": s.strip("$ ").strip(),
                    "garbled": bool(detect_garbled_math(s)),
                })

        # Split page lines into headings and paragraphs
        buf = []
        buf_line_start = 1

        def flush_paragraph():
            nonlocal para_counter, buf, title_candidate, authors_candidate
            if not buf:
                return
            para_text = "\n".join(buf).strip()
            buf = []
            if not para_text:
                return
            # Skip raw markdown separator-only lines
            if re.match(r"^[\|\s:\-]+$", para_text):
                return
            para_counter += 1
            pid = f"p{p_num:02d}_b{para_counter:03d}"
            garb = detect_garbled_math(para_text)
            if garb:
                garbled_hits.append({"paragraph_id": pid, "page": p_num, "reasons": garb, "excerpt": para_text[:120]})

            if not title_candidate and p_num == 1 and current_sec["role"] == "preamble" and 10 <= len(para_text) <= 220:
                first_ln = para_text.splitlines()[0].strip("#* ")
                if not first_ln.lower().startswith(("authors:", "date:", "arxiv:", "preprint")):
                    title_candidate = first_ln
            if not authors_candidate and p_num == 1 and current_sec["role"] == "preamble":
                if para_text.lower().startswith("authors:") or re.search(r"@|university|institute|lab|学院|大学", para_text, re.I):
                    authors_candidate = para_text.replace("Authors:", "").strip()[:240]

            current_sec["paragraphs"].append({
                "paragraph_id": pid,
                "page": p_num,
                "line_start": buf_line_start,
                "text": para_text,
                "garbled_math": garb,
            })
            current_sec["page_end"] = p_num

            # Citations extraction
            for cm in re.finditer(r"\[\d+(?:\s*,\s*\d+)*\]|\([A-Z][A-Za-z]+(?:\s+et\s+al\.?)?,\s*(?:19|20)\d{2}[a-z]?\)", para_text):
                citations.add(cm.group(0))

            # Limitations & metrics sentence scan
            sents = re.split(r"(?<=[.!?。！？])\s+|\n+", para_text)
            for sent in sents:
                s_clean = sent.strip()
                if len(s_clean) < 12:
                    continue
                low_s = s_clean.lower()
                if current_sec["role"] == "discussion_limitations" or any(cue in low_s for cue in LIMITATION_CUES):
                    if len(limitations) < 40 and not s_clean.startswith("|"):
                        limitations.append({
                            "section_id": current_sec["section_id"],
                            "paragraph_id": pid,
                            "page": p_num,
                            "quote": s_clean[:320],
                        })

                # Metrics inventory
                if current_sec["role"] != "references":
                    for nm in NUM_UNIT_RE.finditer(s_clean):
                        val_str = nm.group(1)
                        unit_str = (nm.group(2) or "").strip()
                        # Keep substantive metrics (decimals, percentages, units, or multi-digit stats)
                        if not unit_str and "." not in val_str and len(val_str.replace(",", "").lstrip("+-")) < 2:
                            continue
                        attribution = "prior_work" if any(c in low_s for c in PRIOR_WORK_CUES) else "this_paper"
                        metrics_inventory.append({
                            "value": val_str,
                            "unit": unit_str,
                            "raw_token": (val_str + (" " + unit_str if unit_str else "")).strip(),
                            "attribution": attribution,
                            "section_id": current_sec["section_id"],
                            "paragraph_id": pid,
                            "page": p_num,
                            "context": s_clean[:240],
                        })

        for l_idx, raw_ln in enumerate(lines, start=1):
            stripped = raw_ln.strip()
            if not stripped:
                flush_paragraph()
                continue

            # Check heading patterns
            matched_heading = None
            level = 2
            for hp_idx, hp in enumerate(heading_patterns):
                hm = hp.match(stripped)
                if hm:
                    if hp_idx == 0:
                        level = len(hm.group(1))
                        matched_heading = hm.group(2).strip()
                    elif hp_idx == 1:
                        level = 2 if "." not in hm.group(1) else 3
                        matched_heading = f"{hm.group(1)} {hm.group(2).strip()}"
                    else:
                        level = 2
                        matched_heading = stripped
                    break

            if matched_heading and len(matched_heading) <= 110:
                flush_paragraph()
                if level == 1 and not title_candidate and p_num == 1:
                    title_candidate = matched_heading
                sec_counter += 1
                role = classify_section_role(matched_heading)
                slug = re.sub(r"[^a-z0-9]+", "_", matched_heading.lower()).strip("_")[:28] or f"section_{sec_counter}"
                current_sec = {
                    "section_id": f"sec_{sec_counter:02d}_{slug}",
                    "heading": matched_heading,
                    "level": level,
                    "page_start": p_num,
                    "page_end": p_num,
                    "line_start": l_idx,
                    "role": role,
                    "paragraphs": [],
                }
                sections.append(current_sec)
            else:
                if not buf:
                    buf_line_start = l_idx
                buf.append(raw_ln)

        flush_paragraph()

    # Link extracted PDF images & standalone input images to Figure entries
    all_imgs = list(extracted_images or []) + list(standalone_images or [])
    used_imgs = set()
    for fig in figures:
        f_num_m = FIG_REF_RE.search(fig["figure_id"])
        f_num = f_num_m.group(1) if f_num_m else None
        # 1) Exact match by matched_figure_num or filename
        chosen = None
        for img in all_imgs:
            if img["path"] in used_imgs:
                continue
            if f_num and img.get("matched_figure_num") == f_num:
                chosen = img
                break
            if fig.get("referenced_asset") and os.path.basename(fig["referenced_asset"]).lower() in img["filename"].lower():
                chosen = img
                break
            if f_num and re.search(rf"(?:fig|figure)[_\-]?0?{re.escape(f_num)}\b", img["filename"], re.I):
                chosen = img
                break
        # 2) Same-page extracted image match
        if not chosen:
            for img in all_imgs:
                if img["path"] in used_imgs:
                    continue
                if img.get("page") == fig.get("page"):
                    chosen = img
                    break
        if chosen:
            used_imgs.add(chosen["path"])
            fig["extracted_image_path"] = chosen["path"]
            fig["width_px"] = chosen.get("width_px")
            fig["height_px"] = chosen.get("height_px")
            fig["extraction_method"] = chosen.get("method", fig.get("extraction_method"))

    # Add unlinked standalone figures so they remain accessible
    for img in all_imgs:
        if img["path"] not in used_imgs and img.get("method") == "standalone_input_image":
            idx = len(figures) + 1
            figures.append({
                "figure_id": f"Figure {idx}",
                "canonical_id": f"figure_{idx}",
                "caption": f"Standalone input visual: {img['filename']}",
                "page": 1,
                "section_id": "sec_00_preamble",
                "visual_type": classify_visual_type(img["filename"]),
                "extracted_image_path": img["path"],
                "width_px": img.get("width_px"),
                "height_px": img.get("height_px"),
                "extraction_method": "standalone_input_image",
            })

    # Build narrative spine candidates for downstream slide drafting
    def pick_by_roles(roles, limit=5):
        out = []
        for sec in sections:
            if sec["role"] in roles:
                for p in sec["paragraphs"]:
                    if len(p["text"]) >= 25 and not p["text"].lstrip().startswith("|"):
                        first_sent = re.split(r"(?<=[.!?。！？])\s+", p["text"].replace("\n", " "))[0].strip()
                        out.append({
                            "section_id": sec["section_id"],
                            "heading": sec["heading"],
                            "paragraph_id": p["paragraph_id"],
                            "page": p["page"],
                            "quote": first_sent[:260],
                        })
                        if len(out) >= limit:
                            return out
        return out

    spine = {
        "abstract_and_problem": pick_by_roles(("abstract", "introduction_motivation"), limit=5),
        "method_highlights": pick_by_roles(("method",), limit=6),
        "experiment_highlights": pick_by_roles(("experiments_results", "ablation_analysis"), limit=6),
        "limitations_and_conclusions": (limitations[:4] if limitations else pick_by_roles(("discussion_limitations", "conclusion"), limit=4)),
    }

    full_text_concat = "\n".join(full_lines_all)
    # Reconcile any placeholder section_id (e.g. "sec_tex") on pre-extracted tables/figures/equations to real section IDs
    valid_sec_ids = {s["section_id"] for s in sections}
    role_to_sid = {}
    for s in sections:
        if s["role"] not in role_to_sid:
            role_to_sid[s["role"]] = s["section_id"]
    fallback_sid = sections[1]["section_id"] if len(sections) > 1 else sections[0]["section_id"]
    for t in tables:
        if t.get("section_id") not in valid_sec_ids:
            t["section_id"] = role_to_sid.get("experiments_results") or role_to_sid.get("ablation_analysis") or fallback_sid
    for f in figures:
        if f.get("section_id") not in valid_sec_ids:
            f["section_id"] = role_to_sid.get("method") or role_to_sid.get("experiments_results") or fallback_sid
    for eq in equations:
        if eq.get("section_id") not in valid_sec_ids:
            eq["section_id"] = role_to_sid.get("method") or fallback_sid

    return {
        "title": title_candidate or os.path.splitext(os.path.basename(source_file))[0],
        "authors": authors_candidate or "[NOT_REPORTED]",
        "language_detected": detect_language(full_text_concat),
        "sections": sections,
        "tables": tables,
        "figures": figures,
        "equations": equations,
        "metrics_inventory": metrics_inventory[:400],
        "limitations": limitations,
        "citations_index": sorted(citations)[:120],
        "garbled_math_hits": garbled_hits,
        "narrative_spine_candidates": spine,
        "full_text_char_count": len(full_text_concat),
    }


def extract_constraints(case_obj, task_md_text):
    """Extract explicit presentation constraints from case.json and task.md without fabricating."""
    constraints = {
        "audience": "Academic researchers & conference peers",
        "language": None,
        "duration_minutes": None,
        "min_slides": None,
        "target_slides": None,
        "max_slides": None,
        "required_pptx_path": "/app/output/presentation.pptx",
        "required_pdf_path": "/app/output/presentation.pdf",
        "required_preview_dir": "/app/output/slide_previews",
        "output_contract_keys": [],
        "raw_case_constraints": {},
    }
    if isinstance(case_obj, dict):
        # Scan common constraint containers in case.json
        for k in ("constraints", "presentation_constraints", "requirements", "deck_constraints", "parameters", "spec"):
            val = case_obj.get(k)
            if isinstance(val, dict):
                constraints["raw_case_constraints"].update(val)
        merged = dict(case_obj)
        merged.update(constraints["raw_case_constraints"])

        for k in ("audience", "target_audience"):
            if merged.get(k):
                constraints["audience"] = str(merged[k])
        for k in ("language", "deck_language", "output_language"):
            if merged.get(k):
                constraints["language"] = str(merged[k])
        for k in ("duration_minutes", "talk_minutes", "time_minutes", "duration_min"):
            if merged.get(k) is not None:
                try:
                    constraints["duration_minutes"] = float(merged[k])
                except (TypeError, ValueError):
                    pass
        for k in ("min_slides", "slide_min"):
            if merged.get(k) is not None:
                try:
                    constraints["min_slides"] = int(merged[k])
                except (TypeError, ValueError):
                    pass
        for k in ("max_slides", "slide_max", "slide_limit", "max_pages"):
            if merged.get(k) is not None:
                try:
                    constraints["max_slides"] = int(merged[k])
                except (TypeError, ValueError):
                    pass
        for k in ("target_slides", "slide_count", "num_slides"):
            if merged.get(k) is not None:
                try:
                    val_i = int(merged[k])
                    constraints["target_slides"] = val_i
                except (TypeError, ValueError):
                    pass

        # Parse output_contract
        oc = case_obj.get("output_contract")
        if isinstance(oc, dict):
            req_fields = oc.get("required_fields") or oc.get("fields")
            if isinstance(req_fields, list):
                constraints["output_contract_keys"] = [str(x) for x in req_fields]
            elif isinstance(req_fields, dict):
                constraints["output_contract_keys"] = list(req_fields.keys())
            else:
                # Top-level keys of output_contract dict (excluding metadata keys)
                meta_skip = {"format", "description", "notes", "version", "schema"}
                keys = [k for k in oc.keys() if k not in meta_skip]
                if keys:
                    constraints["output_contract_keys"] = keys
            # Check custom pptx/pdf output paths if declared
            for path_k in ("pptx_path", "presentation_path", "slides_pptx", "deliverable_pptx"):
                if isinstance(oc.get(path_k), str) and oc[path_k].endswith(".pptx"):
                    constraints["required_pptx_path"] = oc[path_k]
        elif isinstance(oc, list):
            constraints["output_contract_keys"] = [str(x) for x in oc]

    # Secondary regex hints from task.md ONLY when case.json did not specify
    if task_md_text:
        if constraints["duration_minutes"] is None:
            m = re.search(r"(\d+)\s*(?:-\s*)?(?:minute|min|分钟)", task_md_text, re.I)
            if m:
                constraints["duration_minutes"] = float(m.group(1))
        if constraints["max_slides"] is None:
            m = re.search(r"(?:at\s+most|max(?:imum)?|不超过|上限)\s*(\d+)\s*(?:slides?|页)", task_md_text, re.I)
            if m:
                constraints["max_slides"] = int(m.group(1))
        if constraints["target_slides"] is None:
            m = re.search(r"(\d+)\s*(?:-|to|–|~)\s*(\d+)\s*(?:slides?|页)", task_md_text, re.I)
            if m:
                lo, hi = int(m.group(1)), int(m.group(2))
                if constraints["min_slides"] is None:
                    constraints["min_slides"] = lo
                if constraints["max_slides"] is None:
                    constraints["max_slides"] = hi
                constraints["target_slides"] = (lo + hi) // 2

    # Choose talk preset
    dur = constraints["duration_minutes"]
    if dur is not None:
        preset = "5min" if dur <= 7 else ("12min" if dur <= 15 else "20min")
    elif constraints["max_slides"] is not None:
        preset = "5min" if constraints["max_slides"] <= 7 else ("12min" if constraints["max_slides"] <= 13 else "20min")
    else:
        preset = "12min"
    constraints["talk_preset"] = preset
    return constraints


def inspect_image_size(path):
    """Read PNG/JPEG pixel dimensions using PIL if available, else stdlib header sniff."""
    try:
        from PIL import Image  # type: ignore
        with Image.open(path) as im:
            return im.width, im.height
    except Exception:
        pass
    try:
        with open(path, "rb") as f:
            head = f.read(32)
            if head.startswith(b"\x89PNG\r\n\x1a\n") and len(head) >= 24:
                import struct
                w, h = struct.unpack(">II", head[16:24])
                return int(w), int(h)
    except Exception:
        pass
    return None, None


def main():
    ap = argparse.ArgumentParser(description="Script 1: Paper, Case & Template Intake for Paper-to-Academic-PPTX.")
    ap.add_argument("--input-dir", default="/input", help="Input directory containing case.json, task.md, paper, and optional template.")
    ap.add_argument("--case-json", default=None, help="Path to case.json (defaults to <input-dir>/case.json).")
    ap.add_argument("--task-md", default=None, help="Path to task.md (defaults to <input-dir>/task.md).")
    ap.add_argument("--work-dir", default="/app/work", help="Working scratch directory.")
    ap.add_argument("--out-index", default=None, help="Output path for paper_deck_index.json.")
    ap.add_argument("--out-brief", default=None, help="Output path for case_brief.json.")
    ap.add_argument("--no-extract-figures", action="store_true", help="Disable extracting figures/crops from PDF.")
    ap.add_argument("--max-pages", type=int, default=80, help="Maximum PDF pages to inspect.")
    args = ap.parse_args()

    os.makedirs(args.work_dir, exist_ok=True)
    case_json_path = args.case_json or os.path.join(args.input_dir, "case.json")
    task_md_path = args.task_md or os.path.join(args.input_dir, "task.md")
    out_index = args.out_index or os.path.join(args.work_dir, "paper_deck_index.json")
    out_brief = args.out_brief or os.path.join(args.work_dir, "case_brief.json")

    case_obj = load_json_safe(case_json_path) or {}
    task_md_text = ""
    if os.path.isfile(task_md_path):
        with open(task_md_path, "r", encoding="utf-8", errors="replace") as f:
            task_md_text = f.read()

    theme_res = load_theme_resources()
    constraints = extract_constraints(case_obj, task_md_text)

    # Walk input-dir to inventory every actual file
    paper_candidates = []
    pptx_candidates = []
    standalone_images = []
    all_input_files = []

    if os.path.isdir(args.input_dir):
        for root, _, filenames in os.walk(args.input_dir):
            for fn in sorted(filenames):
                fp = os.path.join(root, fn)
                rel = os.path.relpath(fp, args.input_dir).replace("\\", "/")
                ext = os.path.splitext(fn)[1].lower()
                all_input_files.append({"rel_path": rel, "abs_path": os.path.abspath(fp), "ext": ext, "bytes": os.path.getsize(fp)})
                if os.path.abspath(fp) in (os.path.abspath(case_json_path), os.path.abspath(task_md_path)):
                    continue
                if ext in (".pptx", ".potx"):
                    pptx_candidates.append(fp)
                elif ext in (".pdf", ".tex", ".md", ".txt", ".xml", ".json"):
                    # Avoid mistaking metadata/rubric JSON for paper unless no other paper exists
                    paper_candidates.append((fp, ext))
                elif ext in (".png", ".jpg", ".jpeg"):
                    w, h = inspect_image_size(fp)
                    standalone_images.append({
                        "page": 1,
                        "path": os.path.abspath(fp),
                        "filename": fn,
                        "width_px": w,
                        "height_px": h,
                        "method": "standalone_input_image",
                    })

    # Prioritize primary paper files: PDF > TEX > MD > XML > TXT > JSON
    prio = {".pdf": 0, ".tex": 1, ".md": 2, ".xml": 3, ".txt": 4, ".json": 5}
    paper_candidates.sort(key=lambda pair: (prio.get(pair[1], 9), os.path.basename(pair[0]).lower()))

    edge_cases = []
    pptx_profiles = [inspect_pptx_file(p) for p in pptx_candidates]
    template_profile = None
    starting_deck_profile = None
    for prof in pptx_profiles:
        if prof["role"] == "starting_deck" and starting_deck_profile is None:
            starting_deck_profile = prof
        elif template_profile is None:
            template_profile = prof
        if prof["errors"]:
            edge_cases.append({"code": "PPTX_TEMPLATE_INSPECT_ERROR", "detail": "; ".join(prof["errors"])})
        # Check placeholder count
        max_phs = max((len(ly["placeholders"]) for ly in prof["layouts"]), default=0)
        if prof["valid_pptx"] and max_phs < 2:
            edge_cases.append({"code": "TEMPLATE_PLACEHOLDER_SHORTAGE", "detail": f"{prof['filename']} layouts have <=1 placeholder; safe content-zone positioning will be used."})

    # Font audit
    req_fonts = []
    for prof in pptx_profiles:
        req_fonts.extend(prof.get("theme_fonts", {}).values())
    req_fonts.extend(["DejaVu Sans", "Liberation Sans"])
    font_probe = probe_installed_fonts()
    font_audit = resolve_font_audit(req_fonts, font_probe, theme_res)
    if font_audit["missing_fonts"]:
        edge_cases.append({
            "code": "FONT_MISSING",
            "detail": f"Fonts unavailable in OS: {font_audit['missing_fonts']}; deterministic substitutions: {font_audit['substitutions']}",
        })

    # Extract paper content
    all_pages = []
    pre_tables, pre_figures, pre_equations = [], [], []
    extracted_images = []
    extraction_backends = []
    source_files_used = []
    tex_title, tex_authors = "", ""
    page_offset = 0

    for fp, ext in paper_candidates:
        rel = os.path.relpath(fp, args.input_dir).replace("\\", "/")
        if ext == ".pdf":
            pdf_res = extract_pdf_pages(fp, args.work_dir, extract_figures=not args.no_extract_figures, max_pages=args.max_pages)
            extraction_backends.append(f"{rel}:{pdf_res['backend']}")
            source_files_used.append({"rel_path": rel, "abs_path": os.path.abspath(fp), "sha256": sha256_file(fp), "type": "pdf", "page_count": pdf_res["page_count"]})
            if pdf_res["encrypted"]:
                edge_cases.append({"code": "PDF_ENCRYPTED", "detail": f"{rel} requires a password and could not be extracted."})
            if pdf_res["low_text_pages"]:
                edge_cases.append({"code": "LOW_TEXT_LAYER", "detail": f"{rel} has low/empty text on pages {pdf_res['low_text_pages']} (OCR recovered: {pdf_res['ocr_pages']})."})
            for w in pdf_res["warnings"]:
                edge_cases.append({"code": "PDF_EXTRACTION_WARNING", "detail": f"{rel}: {w}"})
            for pg in pdf_res["pages"]:
                all_pages.append({"page": pg["page"] + page_offset, "text": pg["text"], "source_file": rel})
            for im in pdf_res["extracted_images"]:
                im["page"] = im["page"] + page_offset
                extracted_images.append(im)
            page_offset += max(1, pdf_res["page_count"])
        elif ext == ".tex":
            raw = open(fp, "r", encoding="utf-8", errors="replace").read()
            tex_res = parse_latex_source(raw, fp)
            extraction_backends.append(f"{rel}:latex_parser")
            source_files_used.append({"rel_path": rel, "abs_path": os.path.abspath(fp), "sha256": sha256_file(fp), "type": "tex", "page_count": 1})
            if tex_res["title"] and not tex_title:
                tex_title = tex_res["title"]
            if tex_res["authors"] and not tex_authors:
                tex_authors = tex_res["authors"]
            pre_tables.extend(tex_res["tables"])
            pre_figures.extend(tex_res["figures"])
            pre_equations.extend(tex_res["equations"])
            all_pages.append({"page": 1 + page_offset, "text": tex_res["text"], "source_file": rel})
            page_offset += 1
        elif ext == ".xml":
            raw = open(fp, "r", encoding="utf-8", errors="replace").read()
            try:
                root = ET.fromstring(raw)
                txt = "\n".join(t.strip() for t in root.itertext() if t and t.strip())
            except Exception:
                txt = re.sub(r"<[^>]+>", " ", raw)
            extraction_backends.append(f"{rel}:xml_text")
            source_files_used.append({"rel_path": rel, "abs_path": os.path.abspath(fp), "sha256": sha256_file(fp), "type": "xml", "page_count": 1})
            all_pages.append({"page": 1 + page_offset, "text": txt, "source_file": rel})
            page_offset += 1
        elif ext == ".json":
            # Only consume JSON paper if no PDF/TEX/MD/TXT was found
            if any(e in (".pdf", ".tex", ".md", ".txt") for _, e in paper_candidates):
                continue
            obj = load_json_safe(fp)
            txt = json.dumps(obj, ensure_ascii=False, indent=2) if obj is not None else ""
            extraction_backends.append(f"{rel}:json_source")
            source_files_used.append({"rel_path": rel, "abs_path": os.path.abspath(fp), "sha256": sha256_file(fp), "type": "json", "page_count": 1})
            all_pages.append({"page": 1 + page_offset, "text": txt, "source_file": rel})
            page_offset += 1
        else:
            raw = open(fp, "r", encoding="utf-8", errors="replace").read()
            extraction_backends.append(f"{rel}:plain_text")
            source_files_used.append({"rel_path": rel, "abs_path": os.path.abspath(fp), "sha256": sha256_file(fp), "type": ext.lstrip("."), "page_count": 1})
            # Respect form-feed page breaks if present
            chunks = raw.split("\f")
            for ch in chunks:
                all_pages.append({"page": 1 + page_offset, "text": ch, "source_file": rel})
                page_offset += 1

    if not all_pages:
        edge_cases.append({"code": "NO_READABLE_PAPER_TEXT", "detail": "No readable source paper pages were extracted from --input-dir."})
        parsed = {
            "title": case_obj.get("title", "[NOT_REPORTED]"),
            "authors": "[NOT_REPORTED]",
            "language_detected": "en",
            "sections": [],
            "tables": [],
            "figures": [],
            "equations": [],
            "metrics_inventory": [],
            "limitations": [],
            "citations_index": [],
            "garbled_math_hits": [],
            "narrative_spine_candidates": {"abstract_and_problem": [], "method_highlights": [], "experiment_highlights": [], "limitations_and_conclusions": []},
            "full_text_char_count": 0,
        }
    else:
        primary_src = source_files_used[0]["rel_path"] if source_files_used else "unknown"
        parsed = parse_structured_pages_to_index(
            all_pages,
            primary_src,
            pre_tables=pre_tables,
            pre_figures=pre_figures,
            pre_equations=pre_equations,
            extracted_images=extracted_images,
            standalone_images=standalone_images,
        )
        if tex_title:
            parsed["title"] = tex_title
        if tex_authors:
            parsed["authors"] = tex_authors

    if parsed["garbled_math_hits"]:
        edge_cases.append({
            "code": "GARBLED_FORMULA_GLYPHS",
            "detail": f"Detected {len(parsed['garbled_math_hits'])} paragraphs with CID/PUA/replacement glyphs; tag affected formulas with [IMAGE_FORMULA] or [UNREADABLE_SOURCE] instead of guessing.",
        })
    unextracted_figs = [f["figure_id"] for f in parsed["figures"] if not f.get("extracted_image_path")]
    if unextracted_figs:
        edge_cases.append({
            "code": "FIGURE_EXTRACTION_UNAVAILABLE",
            "detail": f"Referenced figures without extracted raster crops: {unextracted_figs}. Use grounded data tables/charts or cite verbatim caption with [FIGURE_EXTRACTION_UNAVAILABLE].",
        })

    if not constraints["language"]:
        constraints["language"] = parsed["language_detected"]

    paper_index = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "case_id": case_obj.get("case_id", "unknown_case"),
        "paper_meta": {
            "title": parsed["title"],
            "authors": parsed["authors"],
            "language_detected": parsed["language_detected"],
            "page_count": len(all_pages),
            "full_text_char_count": parsed["full_text_char_count"],
            "extraction_backends": extraction_backends,
            "source_files": source_files_used,
        },
        "sections": parsed["sections"],
        "tables": parsed["tables"],
        "figures": parsed["figures"],
        "equations": parsed["equations"],
        "metrics_inventory": parsed["metrics_inventory"],
        "limitations": parsed["limitations"],
        "citations_index": parsed["citations_index"],
        "garbled_math_hits": parsed["garbled_math_hits"],
        "narrative_spine_candidates": parsed["narrative_spine_candidates"],
        "edge_cases": edge_cases,
    }

    case_brief = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "case_id": case_obj.get("case_id", "unknown_case"),
        "case_json_path": os.path.abspath(case_json_path) if os.path.isfile(case_json_path) else None,
        "task_md_path": os.path.abspath(task_md_path) if os.path.isfile(task_md_path) else None,
        "input_files": all_input_files,
        "constraints": constraints,
        "template_profile": template_profile,
        "starting_deck_profile": starting_deck_profile,
        "font_audit": font_audit,
        "edge_cases": edge_cases,
        "summary_counts": {
            "pages": len(all_pages),
            "sections": len(parsed["sections"]),
            "tables": len(parsed["tables"]),
            "figures": len(parsed["figures"]),
            "extracted_figure_images": sum(1 for f in parsed["figures"] if f.get("extracted_image_path")),
            "equations": len(parsed["equations"]),
            "metrics": len(parsed["metrics_inventory"]),
            "limitations": len(parsed["limitations"]),
        },
    }

    os.makedirs(os.path.dirname(os.path.abspath(out_index)), exist_ok=True)
    with open(out_index, "w", encoding="utf-8", newline="\n") as f:
        json.dump(paper_index, f, ensure_ascii=False, indent=2)

    os.makedirs(os.path.dirname(os.path.abspath(out_brief)), exist_ok=True)
    with open(out_brief, "w", encoding="utf-8", newline="\n") as f:
        json.dump(case_brief, f, ensure_ascii=False, indent=2)

    print(
        f"[INTAKE OK] case_id={case_brief['case_id']} | pages={len(all_pages)} "
        f"sections={len(parsed['sections'])} tables={len(parsed['tables'])} "
        f"figures={len(parsed['figures'])} (imgs={case_brief['summary_counts']['extracted_figure_images']}) "
        f"metrics={len(parsed['metrics_inventory'])} limitations={len(parsed['limitations'])} "
        f"edge_cases={len(edge_cases)}"
    )
    print(f"  index -> {out_index}")
    print(f"  brief -> {out_brief}")


if __name__ == "__main__":
    main()
