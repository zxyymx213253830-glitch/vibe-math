# Academic Presentation Organizer Skill (`w3_slides_org`)

An agent-callable, auditable workflow and Python CLI toolkit for organizing research papers and scientific materials into **audience-calibrated, time-budgeted, evidence-grounded, editable academic presentations** — complete with Assertion-Evidence slides, complementary speaker scripts, slide-to-source evidence mapping, anticipated Q&A backup banks, template/starting-deck preservation, and real rendered PDF/PNG previews.

---

## 1. Key Capabilities & Methodology

Unlike naive "summarize-paper-into-bullets" prompts, this Skill operationalizes five concrete presentation-engineering principles:

1. **Verifiable Talk Goal & Audience Calibration**:
   - Explicitly maps talk presets (`5min_lightning`, `10min_short`, `12min_conference`, `15min_conference`, `25min_defense`, `group_meeting`, `grant_review`) and audience profiles (`conference_peers`, `thesis_committee`, `research_group`, `grant_reviewers`, `interdisciplinary_panel`) into concrete section time ratios, background caps, jargon policies, and Q&A scrutiny priorities (`resources/talk_presets_rubric.json`).
2. **Assertion-Evidence Slide Architecture & Cognitive-Load Linting**:
   - Rejects lazy topic-only slide headers (`"Introduction"`, `"Method"`, `"Results"`, `"实验结果"`) in favor of single-claim assertion titles paired with visual evidence.
   - Enforces bilingual cognitive-load caps (`<= 65` EN words / `<= 120` ZH chars warning; `<= 95` EN / `<= 170` ZH hard error; `<= 5` bullets per slide) and detects speaker-note copy-paste duplication via Jaccard lexical overlap.
3. **Exact Time-Budget & Pacing Algebra**:
   - Allocates integer seconds per main slide strictly summing to the talk budget, separates `main` vs `backup` (`0s` main slot) slides, and cross-checks oral speaker script duration (`~135 wpm` EN / `~220 chars/min` ZH) against each slide's allocated slot.
4. **Traceable Slide-to-Paper Evidence Mapping & Trade-off Ledger**:
   - Indexes every source file's SHA-256 checksum, sections, figures, tables, equations, quantitative numbers, citations, and limitation/caveat sentences with exact locators (`file:pX:LY` or `file:LY`).
   - Preserves a machine-verifiable **Kept vs Cut / Deferred to Backup** trade-off table (`content_tradeoffs`) and calibrates every claim with explicit `evidence_strength` tags (`STRONG_DIRECT`, `MODERATE_CONDITIONAL`, `PRELIMINARY_EXPLORATORY`, `QUALITATIVE_OBSERVATION`, `EXTERNAL_CITED`, `CONTEXT_FRAMING`, `NOT_REPORTED`).
5. **Template/Starting-Deck Preservation, Font Audit & Visual Preview QA**:
   - Pure-Python OOXML inspector reads slide masters, layouts, theme colors/fonts, and existing starting-deck slides even before compilation, cross-checking fonts against `fc-list` to prevent broken glyphs or Tofu boxes on export.
   - Compiles editable `.pptx` (preserving provided `.pptx`/`.potx` templates or adapting starting decks when `python-pptx` is installed, with a zero-dependency pure-Python OOXML `.pptx` fallback) and renders real PDF/PNG previews (`soffice` + `pdftoppm`/`pymupdf` with isolated LibreOffice profile, falling back cleanly to `matplotlib` visual cards + HTML).

---

## 2. Repository Layout

```text
submission/
├── SKILL.md                           # Harbor Agent Skill definition & 4-stage workflow
├── README.md                          # Usage, architecture, dependency matrix & reuse guide
├── GITHUB_URL.txt                     # Public repository link
├── scripts/
│   ├── talk_source_intake.py          # Script 1: Source parser, OOXML inspector, font & narrative indexer
│   ├── slide_plan_builder.py          # Script 2: Scaffolder, pacing/load linter, .pptx compiler & preview renderer
│   └── slides_grounding_verify.py     # Script 3: Independent 9-gate grounding, pacing & contract verifier
├── resources/
│   ├── talk_presets_rubric.json       # Reusable presets, audience profiles, pacing & cognitive-load rules
│   └── presentation_template.md       # Reusable Markdown storyboard, trade-off & Q&A template
└── examples/
    └── minimal_example.md             # Illustrative end-to-end 12-min conference talk walkthrough
```

---

## 3. Dependencies & Graceful Fallback Matrix

All three scripts run on **Python 3.8+ standard library** with zero mandatory external dependencies, and automatically accelerate when scientific/office tools are present:

| Capability | Primary Accelerator (Auto-Detected) | Graceful Fallback |
|---|---|---|
| PDF text & figure extraction | `pymupdf` (`fitz`) -> `pdfplumber` -> `pypdf` | `pdftotext` CLI -> honest `[UNREADABLE_PDF]` disclosure |
| `.docx` source parsing | `python-docx` | Pure-Python OOXML ZIP+XML reader (`word/document.xml`) |
| `.pptx` / `.potx` master & deck inspection | Pure-Python OOXML ZIP+XML inspector (always available) | Always available (stdlib `zipfile` + `xml.etree.ElementTree`) |
| Editable `.pptx` compilation | `python-pptx` (preserves masters/layouts & adapts starting decks; patches `.potx`) | Pure-Python stdlib OOXML `.pptx` writer (valid slides + embedded images + native speaker notes) |
| Visual slide preview rendering (PDF/PNG) | `soffice`/`libreoffice` (isolated profile) + `pdftoppm`/`pymupdf` + `Pillow` contact sheet | `matplotlib` visual 16:9 PDF/PNG renderer -> standalone `slide_preview.html` |
| System font availability audit | `fc-list` (`fontconfig`) | Honest note in `case_brief.json` + conservative `DejaVu Sans` / CJK fallback |

### Optional Local Installation
```bash
pip install python-pptx pymupdf pillow matplotlib python-docx
# On Debian/Ubuntu Linux for full headless Office rendering & font audit:
# sudo apt-get install libreoffice-impress poppler-utils fontconfig fonts-noto-cjk
```

---

## 4. Quickstart (3-Command Pipeline)

```bash
# 1. Intake source materials, templates/starting decks, and system fonts
python3 scripts/talk_source_intake.py --input-dir /input --work-dir /app/work

# 2. Scaffold starter blueprint -> refine /app/work/deck_plan.json -> build editable outputs & previews
python3 scripts/slide_plan_builder.py \
  --talk-index /app/work/talk_index.json \
  --case-brief /app/work/case_brief.json \
  --scaffold /app/work/deck_plan.json

# (After refining /app/work/deck_plan.json with grounded assertions, speaker notes & Q&A:)
python3 scripts/slide_plan_builder.py \
  --talk-index /app/work/talk_index.json \
  --case-brief /app/work/case_brief.json \
  --plan /app/work/deck_plan.json \
  --output-dir /app/output \
  --render-previews \
  --init-checkpoint /app/output/result.json

# 3. Run independent 9-gate verification & finalize result.json
python3 scripts/slides_grounding_verify.py \
  --talk-index /app/work/talk_index.json \
  --case-brief /app/work/case_brief.json \
  --plan /app/work/deck_plan.json \
  --outline /app/output/slide_outline.md \
  --evidence-map /app/output/slide_evidence_map.json \
  --result-json /app/output/result.json \
  --pptx /app/output/presentation.pptx \
  --render-audit /app/work/render_audit.json \
  --report-out /app/work/verify_report.json \
  --strict \
  --finalize-result
```

---

## 5. Independent 9-Gate Verification Coverage (`slides_grounding_verify.py`)

1. **Numeric & Metric Grounding**: Cross-checks every quantitative claim across titles, bullets, speaker notes, and Q&A answers against `talk_index.json` (catching fabricated metrics while distinguishing benign rounding).
2. **Visual Reference Integrity**: Catches invented `Fig. N` / `Table N` / `Eq. (N)` references and enforces `[FIGURE_UNAVAILABLE_PLACEHOLDER]` disclosure when an image file is missing.
3. **Source Locator Validity**: Verifies every locator filename, PDF page bound (`p1..pN`), and line bound (`L1..LM`) against actually ingested files.
4. **Time-Budget & Slide-Count Arithmetic**: Independently recomputes `sum(allocated_seconds)` across main slides (`<= 1.05x` budget) and enforces exact/max slide constraints.
5. **Cognitive Load & Assertion-Evidence Compliance**: Independently enforces word/char limits, bullet limits, non-generic assertion titles, and complementary speaker notes.
6. **Narrative Arc, Limitations & Claim Strength**: Enforces Problem/Method/Evidence/Limitations coverage, checks that source caveats are not hidden, and blocks absolute overclaims (`"always outperforms"`, `"完全证明"`).
7. **Q&A Preparation & Cross-Slide Links**: Validates Q&A existence, slide link targets, and grounded locators.
8. **Editable `.pptx` & Rendered Visual Previews**: Audits `.pptx` ZIP/XML slide & notes counts, leaked placeholder text, and non-empty rendered PDF/PNG previews.
9. **Harbor `result.json` & `output_contract`**: Enforces verbatim `case_id`, all `output_contract` required fields, and `status`/`sources`/`uncertainty`/`change_records`.

---

## 6. Known Limitations & Scope Boundaries

- **Scanned image-only PDFs**: Text extraction requires OCR (`tesseract`) if a PDF has zero text layer; `talk_source_intake.py` flags low-text pages honestly rather than guessing content.
- **Complex vector diagrams & LaTeX formulas**: Extracted text from PDFs may lose spatial math formatting; use `--render-pdf-pages` for visual inspection and mark uncertain equations `[FORMULA_CHECK_REQUIRED]`.
- **Visual aesthetic sign-off**: Automated checks verify slide structure, font availability, cognitive load, and non-blank renders, but final visual polish (custom graphic design or intricate slide animations) still benefits from human review of the rendered PDF/PNG previews.

---

## 7. Reuse & Customization Guide

- **Add custom talk formats or lab rubric thresholds**: Edit `resources/talk_presets_rubric.json` (e.g., add a `3min_poster_pitch` preset or tighten word caps) and pass `--preset-config <custom.json>` to all three scripts.
- **Standalone Storyboard Template**: Reuse `resources/presentation_template.md` directly in Notion, Obsidian, or GitHub PR reviews for group-meeting talk rehearsals.
- **CI / Deck QA Hook**: Run `slides_grounding_verify.py --strict` independently on any research group's slide blueprint + paper index before conference dry runs to catch ungrounded numbers or time overruns automatically.
