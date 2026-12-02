# Grounded Academic Grant Proposal Skill (`w2_grant_writing`)

A self-contained, zero-dependency Harbor Agent Skill for **source-grounded academic grant proposal authoring, 7-element alignment auditing, budget/timeline arithmetic verification, and anti-hallucination verification** (`写作14｜基金申请书写作`).

## 1. Design Methodology

Baseline LLM agents routinely fail on academic grant writing in four predictable ways:
1. **Policy slogan stacking (立不住)**: Replacing concrete scientific bottlenecks with generic slogans.
2. **Unverifiable hype (说不准)**: Claiming "首次提出 / 国际领先 / 填补空白 / first ever / paradigm shift" without contrasting against specific prior works.
3. **Broken plan structure & arithmetic (对不上)**: Declaring 3 Specific Aims while designing only 2 Work Packages/Technical Routes, omitting risk contingencies, scheduling milestones past the project end date, or presenting budget subtotals that fail to sum or exceed the funding cap.
4. **Attribution & provenance hallucination (查不到)**: Misattributing external authors' source papers to the grant applicant/PI, inventing fake preliminary metrics, fake PI *Nature/Science* publications, fake H-index values, or fabricated IRB/IACUC approval numbers.

This skill pairs `SKILL.md` with **three deterministic Python CLI verification tools** and **two reusable multi-agency grant assets** (`resources/grant_review_rubric.json`, `resources/grant_templates.md`) aligned with **NSFC**, **NIH (R01/R21)**, **NSF**, **Horizon Europe**, and **Organizer-Workorder simulated cases**:

```text
/input/ (case.json, task.md, organizer-workorder.json, PDF/MD/TEX/BIB/CSV/DOCX)
   │
   ▼  Stage 1: scripts/grant_intake_extract.py
/app/work/grant_index.json + /app/work/case_brief.json
   │  (source_id locators, call constraints, domain-label audit,
   │   External-Author vs Applicant guard, missing_fields inventory)
   ▼  Stage 2: scripts/grant_alignment_audit.py (--init-checkpoint --allow-partial)
/app/work/grant_alignment.json + Early Partial /app/output/result.json
   │  (Aim->WP->Method->Milestone->Deliverable->Budget graph,
   │   exact Decimal budget/timeline arithmetic, hype/risk/7-element checks)
   ▼  Stage 3: Draft submission-ready proposal + 4 verification tables
/app/output/grant_proposal.md (or .tex/.docx + rendered PDF/PNG previews)
   │
   ▼  Stage 4: grant_alignment_audit.py (strict) + grant_grounding_verify.py
/app/work/grounding_report.json + Verified Final /app/output/result.json
```

## 2. Package Structure

| Path | Role |
|---|---|
| `SKILL.md` | Agent operational contract, runtime paths, 4-stage CLI workflow, and exception matrix |
| `README.md` | Installation, dependency matrix, quickstart, methodology, limitations, and reuse guide |
| `scripts/grant_intake_extract.py` | Stage-1 deterministic parser & constraint/attribution/missing-field extractor |
| `scripts/grant_alignment_audit.py` | Stage-2/4 traceability graph, Decimal budget/timeline arithmetic, reviewer-readiness linter, and early checkpointer |
| `scripts/grant_grounding_verify.py` | Stage-4 strict citation, metric, attribution, approval-code, disclosure, and `output_contract` verifier |
| `resources/grant_review_rubric.json` | Reusable multi-agency review rubric (NSFC/NIH/NSF/Horizon/Workorder), 7-element map, hype/slogan blacklists, honesty tags |
| `resources/grant_templates.md` | Reusable Chinese (NSFC) & English (NIH/NSF) proposal skeletons + 4 traceability/risk/evidence-chain matrices |
| `examples/minimal_example.md` | Clearly labeled illustrative end-to-end walkthrough (input, commands, and sample outputs) |
| `GITHUB_URL.txt` | Public GitHub repository link to this skill package |

## 3. Installation & Dependency Matrix

No external package installation is required—the complete pipeline runs on **Python 3.8+ standard library**.

| Capability | Zero-Dependency Baseline (Always Available) | Optional Accelerators (Auto-Detected with Graceful Fallback) |
|---|---|---|
| Core CLI, JSON, CSV/TSV, Markdown, LaTeX, BibTeX, Arithmetic (`Decimal`) | Python 3.8+ stdlib | — |
| `.docx` extraction | Pure stdlib `zipfile` + `xml.etree.ElementTree` (`word/document.xml`) | `python-docx` |
| `.pdf` text extraction | Stdlib fallback + explicit warning | `pymupdf` (`fitz`) → `pdfplumber` → `pypdf`/`PyPDF2` → `pdftotext` CLI |
| Scanned PDF OCR | Explicit `SCANNED_OR_EMPTY_PDF` + `[UNREADABLE_SOURCE]` guidance | `pdftoppm` + `tesseract` CLI (bounded auto-fallback) |
| Rendered Office/LaTeX previews (when requested by case) | Markdown fallback | `libreoffice`, `xelatex`/`pdflatex`, `pdftoppm` |

### Local Installation (Optional Accelerators)
```bash
# Optional PDF / DOCX accelerators (not required for baseline execution)
pip install pymupdf pdfplumber pypdf python-docx
```

## 4. Quickstart

```bash
# Stage 1: Index all /input/ files, extract constraints, detect attribution & missing fields
python3 /skills/weekly-skill/scripts/grant_intake_extract.py \
  --input-dir /input --work-dir /app/work

# Stage 2: Audit /app/work/grant_plan.json and write honest early checkpoint
python3 /skills/weekly-skill/scripts/grant_alignment_audit.py \
  --index /app/work/grant_index.json \
  --plan /app/work/grant_plan.json \
  --out /app/work/grant_alignment.json \
  --init-checkpoint /app/output/result.json \
  --allow-partial

# Stage 4 (after drafting /app/output/grant_proposal.md & final /app/output/result.json):
python3 /skills/weekly-skill/scripts/grant_alignment_audit.py \
  --index /app/work/grant_index.json \
  --plan /app/work/grant_plan.json \
  --draft /app/output/grant_proposal.md \
  --out /app/work/grant_alignment.json

python3 /skills/weekly-skill/scripts/grant_grounding_verify.py \
  --index /app/work/grant_index.json \
  --case /input/case.json \
  --draft /app/output/grant_proposal.md \
  --result /app/output/result.json \
  --alignment /app/work/grant_alignment.json \
  --out /app/work/grounding_report.json
```

## 5. Limitations & Boundaries

- **No fabrication of missing scientific or applicant facts**: When `/input/` lacks PI publications, pilot experiments, institutional approvals, or budgets, the skill refuses to invent them and requires explicit `[MISSING_IN_SOURCE:<field>]` / `[TO_BE_CONFIRMED_BY_PI]` tags for human PI completion.
- **No external web citation lookup**: Citation verification is strictly closed-world against `/input/`; any reference not grounded in `/input/` is flagged rather than assumed valid.
- **PDF fidelity depends on text layer**: For heavily scanned or corrupted CID-encoded PDFs without OCR binaries, Script 1 flags `SCANNED_OR_EMPTY_PDF` / `GARBLED_TEXT_DETECTED` so illegible regions are transparently marked `[UNREADABLE_SOURCE:<locator>]`.
- **Heuristic prose linting complements human scientific judgment**: Deterministic rules catch broken aim-to-budget links, arithmetic drift, hype phrases, misattribution, and ungrounded numbers, while domain-specific experimental plausibility still benefits from PI sign-off.

## 6. Reuse & Maintenance

- Researchers can reuse `resources/grant_review_rubric.json` and `resources/grant_templates.md` directly for NSFC, NIH, NSF, or Horizon Europe proposals, or run `scripts/grant_alignment_audit.py` and `scripts/grant_grounding_verify.py` as pre-submission CI checks on any Markdown/LaTeX grant manuscript.
- Maintain `hype_blacklist` and `slogan_blacklist` in `resources/grant_review_rubric.json` to customize agency- or discipline-specific style rules without editing Python code.
