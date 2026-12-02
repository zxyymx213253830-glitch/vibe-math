# Thesis Proposal & Research Plan Skill (`w2_proposal` / 写作15｜开题报告与研究计划书)

A self-contained, deterministic Harbor Agent Skill for authoring, restructuring, auditing, and verifying **thesis opening reports (开题报告)** and **research plans / grant proposals (研究计划书)** with full source-to-claim traceability and zero fabricated citations or preliminary data.

---

## 1. Key Capabilities & Methodology

Standard LLM-authored proposals routinely fail committee review on four concrete axes: (1) generic cliché backgrounds that list literature instead of isolating a falsifiable gap, (2) disconnected chapters/methods/outcomes that do not map 1-to-1 to research questions, (3) infeasible timelines with chronological dependency inversions or over-budget plans, and (4) hallucinated references or fabricated pilot experiment metrics.

This Skill solves all four axes deterministically around the **Four Pillars** and **Seven Mandatory Elements (七要素)**:

1. **立得住 (Grounded & Falsifiable)**: Extracts all constraints, preliminary data, and literature from `/input/` first, enforcing **Known — Unknown — To-Be-Verified (`已知—未知—待验证`)** gap synthesis and 1–3 focused, falsifiable RQs plus Key Scientific Problems (`关键科学问题`) and explicit Innovation Boundaries.
2. **对得上 (Closed-Loop Traceability DAG)**: Programmatically audits the complete chain:
   `Gap -> RQ -> Measurable Objective (metric/threshold/sample/baseline/timepoint) -> Chapter/Content -> Technical Step (I/O/dependencies) -> Validation Plan -> Schedule Phase/Milestone -> Expected Outcome (assessment criteria)`.
3. **排得开 (Schedule, Critical Path & Budget Arithmetic)**: Validates monthly/quarterly phase bounds against the degree/project horizon, runs Kahn's topological sort to catch dependency cycles and timeline inversions, computes the exact **Critical Path** and **Parallel Tracks**, generates verified Mermaid route & schedule tables, and reconciles itemized budgets against funding caps.
4. **说得清 (4-Category Risk Control & Zero-Hallucination Grounding Gate)**: Enforces coverage of `data_acquisition`, `method_feasibility`, `schedule_progress`, and `ethics_compliance` risks (each with Trigger Signal, Impact Scope, Fallback Plan, and in-horizon Decision Gate), then audits every inline citation (`[N]`, `\cite{key}`, `(Author, Year)`), preliminary result claim, source locator, `[MISSING_IN_SOURCE:<field>]` disclosure, and Harbor `output_contract` key before completion.

---

## 2. Installation & Runtime Dependencies

### Harbor Platform Installation
Place the contents of `submission/` under `/skills/weekly-skill/`. No compilation, external API keys, or network access is required.

### Zero-Dependency Baseline + Optional Accelerators Matrix

| Capability | Zero-Dependency Baseline (Python 3.8+ Stdlib) | Optional Accelerator(s) | Behavior When Optional Missing |
|---|---|---|---|
| Text / Markdown / LaTeX / BibTeX / RIS / JSON / CSV / TSV | Built-in custom parsers (100% stdlib) | — | Full fidelity |
| YAML config / metadata | Built-in stdlib YAML subset parser | `PyYAML` (`yaml`) | Automatic graceful fallback |
| Word documents (`.docx`) | Built-in `zipfile` + `xml.etree.ElementTree` (`word/document.xml`) | `python-docx` | Automatic graceful fallback |
| PDF extraction (`.pdf`) | `pdftotext` CLI fallback | `pymupdf` (`fitz`) -> `pdfplumber` -> `pypdf` | Tries chain in order; logs `[UNREADABLE:file:pN]` if none available or page is scanned |
| Structural, DAG, Gantt, Budget & Grounding Audits | 100% Python stdlib (`proposal_structure_audit.py`, `proposal_grounding_verify.py`) | — | Full fidelity |
| Optional Office / LaTeX / Chart Rendering | Editable `.md` + Mermaid text delivered directly | `soffice` (LibreOffice), `xelatex`/`pdflatex`, `pdftoppm`, `matplotlib` | Logs missing renderer honestly in `uncertainty.execution_failure` |

---

## 3. Package Layout

```text
submission/
├── SKILL.md                              # Agent workflow, Harbor runtime contract, honesty rules
├── README.md                             # Documentation, dependency matrix, methodology, reuse guide
├── GITHUB_URL.txt                        # Public GitHub repository link
├── scripts/
│   ├── proposal_intake_extract.py        # Script 1: Multi-format intake, constraint & bibliography indexer
│   ├── proposal_structure_audit.py       # Script 2: 7-element, closed-loop DAG, Gantt/budget & rigor auditor
│   └── proposal_grounding_verify.py      # Script 3: Citation, anti-fabrication, locator & output_contract verifier
├── resources/
│   ├── proposal_defense_rubric.json      # 6-dimension defense committee rubric mapped to automated checks
│   └── proposal_templates.md             # Bilingual (ZH/EN) proposal templates & proposal_plan.json schema
└── examples/
    └── minimal_example.md                # Clearly labeled illustrative end-to-end example
```

---

## 4. Quickstart (Exact 4-Stage CLI Commands)

```bash
# Stage 1: Index all /input/ files, constraints, bibliography, and missingness
python3 /skills/weekly-skill/scripts/proposal_intake_extract.py \
  --input-dir /input \
  --work-dir /app/work

# Stage 2: Audit structured proposal_plan.json & emit honest early checkpoint
python3 /skills/weekly-skill/scripts/proposal_structure_audit.py \
  --index /app/work/proposal_index.json \
  --plan /app/work/proposal_plan.json \
  --case-json /input/case.json \
  --rubric /skills/weekly-skill/resources/proposal_defense_rubric.json \
  --out /app/work/proposal_audit.json \
  --init-checkpoint /app/output/result.json \
  --strict

# Stage 3: Draft editable /app/output/proposal.md (using resources/proposal_templates.md
# and proposal_audit.json["generated_artifacts"]) and finalize /app/output/result.json

# Stage 4: Run strict citation, anti-fabrication, locator & output_contract verification
python3 /skills/weekly-skill/scripts/proposal_grounding_verify.py \
  --index /app/work/proposal_index.json \
  --audit /app/work/proposal_audit.json \
  --draft /app/output/proposal.md \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --out /app/work/grounding_report.json \
  --strict
```

See [examples/minimal_example.md](examples/minimal_example.md) for a complete illustrative walkthrough (explicitly labeled as synthetic, not a formal benchmark case).

---

## 5. Limitations & Scope Boundaries

1. **No external web search or live literature retrieval**: This Skill audits strictly against the local `/input/` corpus. If references are missing from `/input/`, it flags `[MISSING_IN_SOURCE:literature_pool]` rather than inventing citations from memory.
2. **Heuristic prose & metric detectors**: While DAG dependencies, timeline arithmetic, budget sums, citation-to-pool mappings, locator bounds, and `output_contract` fields are verified with exact deterministic logic, natural-language detection of subtle paraphrased overclaims or implicit scientific validity still benefits from advisor/domain-expert review (`[TO_BE_CONFIRMED]`).
3. **Scanned/image-only PDFs**: Without an OCR engine, image-only PDF pages are explicitly flagged `[UNREADABLE:file:pN]` rather than silently skipped or guessed.
4. **Diagnostic rubric != official benchmark score**: `resources/proposal_defense_rubric.json` and `internal_structural_readiness` provide transparent internal defense-readiness checks and never fabricate platform evaluation scores.

---

## 6. Reuse & Extension Guide

- **Graduate students & PIs**: Run `proposal_intake_extract.py` on your folder of advisor notes, guidelines, and `.bib`/`.ris` exports; map your proposal into `proposal_plan.json` (Template C in `resources/proposal_templates.md`); run `proposal_structure_audit.py --strict` to catch unlinked chapters, schedule inversions, or missing risk gates before committee defense; then verify your final Markdown/LaTeX draft with `proposal_grounding_verify.py --strict`.
- **Other AI Agents / Pipelines**: Import the JSON outputs (`proposal_index.json`, `proposal_audit.json`, `grounding_report.json`) as deterministic guardrails inside multi-agent academic writing or grant-review pipelines.
- **Customizing defense criteria**: Edit `resources/proposal_defense_rubric.json` to adjust dimension weights or institutional anchors while keeping the automated check codes aligned.
