# Minimal End-to-End Example (Illustrative Only)

> **[ILLUSTRATIVE EXAMPLE — NOT A FORMAL CASE]**
> All files, metrics, citations, and outputs below are synthetic examples created solely to demonstrate the Skill's CLI interface and 5-stage governance workflow. They do **not** represent formal evaluation cases or pre-baked answers.

---

## 1. Illustrative Input Directory (`/input/`)

Suppose a case provides a 4-chapter bilingual thesis workspace with sectioned working chapters, an experiment summary table, a BibTeX library, and an organizer edit workorder:

```text
/input/
├── case.json
├── task.md
├── organizer-edit-workorder.json
├── references.bib
├── experiment_results.csv
└── chapters/
    ├── ch01_intro.md
    ├── ch02_method.md
    ├── ch03_experiments.md
    └── ch04_conclusion.md
```

Example `/input/case.json`:
```json
{
  "case_id": "example-thesis-001",
  "title": "Adaptive Graph Distillation for Low-Latency Sensor Networks",
  "language": "zh-en",
  "output_contract": {
    "required_fields": [
      "case_id",
      "status",
      "manuscript_path",
      "glossary_path",
      "sources",
      "uncertainty",
      "change_records"
    ]
  }
}
```

Example `/input/organizer-edit-workorder.json`:
```json
{
  "offline_local_scope": true,
  "edit_targets": ["ch02_method.md", "ch03_experiments.md", "ch04_conclusion.md"],
  "protected_files": ["ch01_intro.md"],
  "notes": "Harmonize notation, align headline accuracy with experiment_results.csv, and fix dangling Table/Section references without rewriting Chapter 1."
}
```

---

## 2. Step-by-Step Invocation

### Stage 1: Corpus Intake & Conflict Pre-Screen
```bash
python3 /skills/weekly-skill/scripts/thesis_corpus_intake.py \
  --input-dir /input \
  --work-dir /app/work
```

Illustrative stdout:
```text
[INTAKE OK] case_id=example-thesis-001 | files=9 | working_chapters=4
  workorder=organizer-edit-workorder.json | contract_fields=['case_id', 'status', 'manuscript_path', 'glossary_path', 'sources', 'uncertainty', 'change_records']
  symbols=5 (conflicts=1) | acronyms=4 (conflicts=0) | bilingual_terms=3 (drift=1)
  bibliography_entries=6 | warnings=0
  wrote: /app/work/case_brief.json, /app/work/thesis_index.json, /app/work/global_registry.json
```

Script 1 immediately surfaces two pre-existing cross-chapter defects from `/app/work/global_registry.json`:
- Symbol `\lambda` was defined as `regularization weight` in `ch02_method.md:L18` and overloaded as `decay rate` in `ch03_experiments.md:L22`.
- English term `Knowledge Distillation` drifted between `知识蒸馏` (`ch01_intro.md:L14`) and `知识提炼` (`ch04_conclusion.md:L19`).

### Stage 2 & 3: Surgical Revision + Cross-Chapter Audit & Checkpoint
After copying `/input/chapters` to `/app/output/chapters`, resolving the symbol conflict (renaming the Ch. 3 decay rate to `$\gamma$`), unifying `知识蒸馏`, fixing a dangling `Section 3.9` reference, aligning Abstract/Conclusion accuracy (`91.8%`) with `experiment_results.csv:L2`, and tagging an unreported hardware power metric with `[MISSING_IN_SOURCE:edge_power_watts]`, run Script 2:

```bash
python3 /skills/weekly-skill/scripts/cross_chapter_audit.py \
  --manuscript /app/output/chapters \
  --index /app/work/thesis_index.json \
  --registry /app/work/global_registry.json \
  --case-brief /app/work/case_brief.json \
  --baseline /input/chapters \
  --output /app/work/cross_chapter_audit.json \
  --glossary-out /app/output/global_glossaries_and_tables.md \
  --init-checkpoint /app/output/result.json \
  --mark-complete
```

Illustrative stdout:
```text
[AUDIT PASS] files=4 | chapters=4 | errors=0 warnings=0 info=0
```

### Stage 5: Independent Strict Grounding & Contract Verification
After ensuring `/app/output/result.json` includes verified source locators and mirrors `[MISSING_IN_SOURCE:edge_power_watts]` inside `uncertainty`, run Script 3:

```bash
python3 /skills/weekly-skill/scripts/thesis_grounding_verify.py \
  --manuscript /app/output/chapters \
  --result-json /app/output/result.json \
  --index /app/work/thesis_index.json \
  --case-json /input/case.json \
  --audit-json /app/work/cross_chapter_audit.json \
  --glossary /app/output/global_glossaries_and_tables.md \
  --report-out /app/work/grounding_verify_report.json \
  --strict
```

Illustrative stdout:
```text
[VERIFY PASS] case_id=example-thesis-001 | errors=0 warnings=0 | numbers=12/12 grounded | cites=5 refs=5
```

---

## 3. Illustrative `/app/output/result.json` (Sample Output)

```json
{
  "case_id": "example-thesis-001",
  "status": "completed",
  "manuscript_path": "/app/output/chapters",
  "glossary_path": "/app/output/global_glossaries_and_tables.md",
  "sources": [
    {"locator": "experiment_results.csv:L2-L5", "claim": "Main accuracy 91.8% and latency 4.2 ms"},
    {"locator": "references.bib:L1-L40", "claim": "Grounded 5 bibliography citations"}
  ],
  "uncertainty": [
    {
      "marker": "[MISSING_IN_SOURCE:edge_power_watts]",
      "locator": "ch03_experiments.md:L48",
      "reason": "Power consumption in watts was requested in discussion but absent from /input/experiment_results.csv."
    }
  ],
  "change_records": [
    {"file": "ch01_intro.md", "modified": false, "lines_added": 0, "lines_removed": 0, "preservation_ratio": 1.0},
    {"file": "ch02_method.md", "modified": true, "lines_added": 3, "lines_removed": 2, "preservation_ratio": 0.96},
    {"file": "ch03_experiments.md", "modified": true, "lines_added": 5, "lines_removed": 4, "preservation_ratio": 0.92},
    {"file": "ch04_conclusion.md", "modified": true, "lines_added": 2, "lines_removed": 2, "preservation_ratio": 0.94}
  ]
}
```
