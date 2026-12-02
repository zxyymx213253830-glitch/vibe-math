# `w6-tech-transfer` — Scientific Knowledge Transfer & Translational Writing Skill

Version: `1.0.0`
Challenge Track: 写作17｜科研成果转化写作 (`challenge-a7eb6816`)

---

## 1. Overview & Design Goals

`w6-tech-transfer` equips an AI Agent (and human researchers) with a reproducible, deterministic, 4-stage workflow for converting primary research outputs (papers, abstracts, technical reports, tabular results) into target-audience deliverables (popular science articles, grant/project application briefs, policy/clinical decision briefs, tech-transfer/industry pitches, science press releases, or structured cross-disciplinary/bilingual digests).

It directly targets the four core failure modes of baseline agents:

| Pillar | Chinese Target | Deterministic Safeguard Built Into This Skill |
|---|---|---|
| Comprehensible | **读得懂** | Audience profile rules, mandatory first-use acronym expansion check, raw LaTeX formula gate for public genres, bounded-analogy policy |
| Evidence-Retaining | **留得住** | Automated `P0/P1/P2` content retention triage preserving headline numbers, units, baselines, sample sizes (`n`), stats, qualifiers, and figure/table IDs |
| Calibrated & Consistent | **说得准** | 5-level epistemic claim-strength ladder (`L1`–`L5`), negation-aware correlation-to-causation & preclinical-to-clinical overclaim detector, locked glossary with forbidden-synonym enforcement |
| Editable & Traceable | **接得住** | Complete editable target manuscript + paragraph-to-source traceability map + rationale-backed change log + structured author-confirmation register |

---

## 2. Package Manifest

```text
submission/
├── SKILL.md                                     # Agent operational protocol & Harbor runtime contract
├── README.md                                    # Ecosystem documentation, dependencies & usage guide
├── GITHUB_URL.txt                               # Public repository reference
├── scripts/
│   ├── transfer_intake.py                       # Stage 1: Multi-format ingestion, fact ledger & anomaly preflight
│   ├── transfer_planner.py                      # Stage 2: Audience/genre plan, P0/P1/P2 triage, glossary & early checkpoint
│   └── transfer_verify.py                       # Stage 4: Independent 8-gate strict verifier & Markdown report exporter
├── resources/
│   ├── genre_profiles.json                      # Reusable specs for 6 translational genres (ZH/EN)
│   ├── claim_calibration_ladder.json            # Reusable L1-L5 epistemic ladder & qualifier checklists
│   └── retention_and_handoff_templates.md       # Reusable P0/P1/P2, glossary, traceability, changelog & exception templates
└── examples/
    └── minimal_call_example.md                  # Synthetic end-to-end illustrative call example
```

---

## 3. Dependencies & Runtime Compatibility

- **Core runtime**: Python `3.8+` using **standard library only** (zero required pip installs).
- **Optional multi-backend document fallbacks** (auto-detected gracefully if installed in the container):
  - PDF extraction order: `pymupdf` (`fitz`) -> `pdfplumber` -> `pypdf` / `PyPDF2` -> `pdftotext` CLI.
  - DOCX extraction order: `python-docx` -> pure-stdlib `zipfile` + `xml.etree.ElementTree` parser.
  - Text/Markdown/LaTeX/CSV/TSV/JSON/JSONL/HTML/XML: pure Python stdlib.
- **No external network calls, no hidden credentials, no pre-baked evaluation answers.**

---

## 4. Quickstart (Standalone or Harbor Container)

```bash
# 1. Stage 1 — Intake & Fact Ledger
python3 scripts/transfer_intake.py \
  --input-dir /input \
  --work-dir /app/work \
  --output-ledger /app/work/source_ledger.json \
  --output-brief /app/work/case_brief.json

# 2. Stage 2 — Plan, Locked Glossary, Scaffolds & Honest Early Checkpoint
python3 scripts/transfer_planner.py \
  --brief /app/work/case_brief.json \
  --ledger /app/work/source_ledger.json \
  --output-plan /app/work/transfer_plan.json \
  --output-glossary /app/output/locked_glossary.json \
  --scaffold-trace /app/output/paragraph_traceability.json \
  --scaffold-changelog /app/output/change_log.json \
  --init-checkpoint /app/output/result.json

# 3. Stage 3 — Draft complete editable manuscript & finalize JSON handoff logs

# 4. Stage 4 — Strict 8-Gate Independent Verification & Companion Markdown Export
python3 scripts/transfer_verify.py \
  --manuscript /app/output/translational_draft.md \
  --brief /app/work/case_brief.json \
  --ledger /app/work/source_ledger.json \
  --plan /app/work/transfer_plan.json \
  --glossary /app/output/locked_glossary.json \
  --trace /app/output/paragraph_traceability.json \
  --changelog /app/output/change_log.json \
  --result /app/output/result.json \
  --output-report /app/work/verify_report.json \
  --export-reports \
  --strict
```

---

## 5. Known Boundaries & Maintenance Notes

- **OCR scope**: For scanned image-only PDFs without an embedded text layer, `transfer_intake.py` flags `UNREADABLE_OR_GARBLED` rather than guessing; run `pdftoppm` + `tesseract` externally if OCR is permitted in the environment, or retain `[UNREADABLE]` disclosures.
- **Semantic nuance**: Regex-based calibration and numeric fidelity verification catch structural/lexical drift reliably, while subtle domain-specific analogy accuracy still benefits from the `needs_author_confirm` flag for final author review.
- **Extensibility**: New target genres or disciplinary qualifier categories can be added directly to `resources/genre_profiles.json` and `resources/claim_calibration_ladder.json` without changing Python code.
