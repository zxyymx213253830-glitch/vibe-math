# Research Methodology & Statistical Review Skill (`w1_stat_review`)

A self-contained, zero-dependency-baseline Harbor Agent Skill for reproducible, source-grounded **research methodology and statistical auditing** across empirical, clinical, experimental, meta-analytic, and machine-learning manuscripts.

---

## 1. Package Layout

```text
submission/
├── SKILL.md                           # Harbor skill specification & 4-stage workflow
├── README.md                          # Installation, dependency matrix, rationale & reuse guide
├── GITHUB_URL.txt                     # Public repository pointer
├── scripts/
│   ├── stat_intake_extract.py         # Stage 1: Multi-format intake, locator indexing & stat extraction
│   ├── stat_audit_engine.py           # Stage 2: Exact p-value recomputation, CI/N/GRIM & rubric engine
│   └── review_grounding_verify.py     # Stage 4: Quote, locator, number, calibration & contract gate
├── resources/
│   ├── stat_review_rubric.json        # Reusable 5-core / 6-broad checklist, taxonomy & design matrix
│   └── review_templates.md            # Reusable discipline-specific audit report templates
└── examples/
    └── minimal_example.md             # Clearly labeled illustrative end-to-end example
```

---

## 2. Installation & Dependency Matrix

No external package installation is strictly required: all three CLI scripts run cleanly on **Python 3.8+ standard library alone**. Optional scientific/PDF/OCR packages accelerate rich-document parsing automatically when present and degrade gracefully when absent.

| Component | Baseline (Zero-Dependency Stdlib) | Optional Accelerators (Auto-Detected) | Behavior When Optional Tool Is Absent |
|---|---|---|---|
| Statistical CDFs (`t`, `F`, `chi2`, `z`, `r`) | Pure-Python Lentz continued-fraction `I_x(a,b)` & `Q(a,x)` + `math.erfc` (`<1e-9` parity with SciPy) | `scipy` (`scipy.stats`), `numpy` | Falls back transparently to `stdlib_pure_python` |
| Plain text / TeX / MD / CSV / TSV / JSON / HTML / XML / code | Native Python stdlib parsers + CSV summary statistics | — | Always available |
| DOCX manuscripts | Native Python `zipfile` + `xml.etree.ElementTree` | — | Always available |
| PDF manuscripts | Explicit `[UNREADABLE]` fallback warning if no PDF parser exists | `pymupdf` (`fitz`) → `pdfplumber` → `pypdf`/`PyPDF2` → `pdftotext` CLI | Cascades in priority order; never crashes |
| Scanned PDF pages (OCR) | Flags low-text pages (`<30` chars) with `[UNREADABLE]` | `pytesseract` + `fitz` + `Pillow` (or `tesseract` + `pdftoppm`) | Records `[UNREADABLE]` in `warnings` and `uncertainty` |

Optional local installation (if desired outside Harbor):

```bash
pip install scipy pymupdf pdfplumber pypdf pytesseract pillow
```

---

## 3. Quickstart

### Harbor Runtime Invocation (Default Paths)

```bash
# Stage 1: Ingest /input/case.json, /input/task.md, and all source files
python3 /skills/weekly-skill/scripts/stat_intake_extract.py \
  --input-dir /input --work-dir /app/work

# Stage 2: Deterministic statistical audit + early checkpoint deliverable
python3 /skills/weekly-skill/scripts/stat_audit_engine.py \
  --work-dir /app/work \
  --rubric /skills/weekly-skill/resources/stat_review_rubric.json \
  --emit-draft-report /app/output/stat_review_report.md \
  --emit-draft-result /app/output/result.json

# Stage 3: Refine qualitative findings, report markdown, and custom output_contract fields

# Stage 4: Mandatory grounding, severity-calibration, and output_contract gate
python3 /skills/weekly-skill/scripts/review_grounding_verify.py \
  --result-json /app/output/result.json \
  --report-md /app/output/stat_review_report.md \
  --work-dir /app/work \
  --case-json /input/case.json \
  --out /app/work/grounding_audit.json
```

### Standalone Local Run on Any Manuscript Folder

Put your manuscript (`.pdf`, `.md`, `.tex`, `.docx`, `.txt`, and optional `.csv` data) in `./my_paper/` and run:

```bash
python3 scripts/stat_intake_extract.py --input-dir ./my_paper --work-dir ./work
python3 scripts/stat_audit_engine.py --work-dir ./work --rubric resources/stat_review_rubric.json \
  --emit-draft-report ./out/stat_review_report.md --emit-draft-result ./out/result.json
python3 scripts/review_grounding_verify.py --result-json ./out/result.json \
  --report-md ./out/stat_review_report.md --work-dir ./work --out ./work/grounding_audit.json
```

Pass `--force-stdlib` to `stat_audit_engine.py` to test or reproduce results strictly without `scipy`.

---

## 4. Design Rationale (Why This Outperforms a Baseline LLM Agent)

Baseline LLM reviewers typically suffer from four recurring failure modes identified in peer-review workflows:

1. **Inability to compute exact statistical distributions**: LLMs approximate p-values by intuition and miss non-obvious reporting discrepancies (e.g., `t(28) = 1.20` claiming `p = 0.003`, or `F(2, 45) = 3.12` claiming `p = 0.004`). `stat_audit_engine.py` recomputes exact p-values with rounding-interval feasibility (`[p_min, p_max]`) and one-tailed sensitivity, separating genuine **decision errors** from harmless rounding drift.
2. **Conflating "unreported" with "done wrong" (defect-hunting bias)**: Baseline reviewers frequently mark missing details as "major errors" or force defects onto clean manuscripts. This skill enforces a strict 6-category taxonomy (`verified_error`, `insufficient_evidence [NOT_REPORTED]`, `reporting_standard`, `advisory_suggestion`, `needs_verification`, `sound_practice`) plus a study-design applicability matrix so observational or ML papers are never penalized for lacking clinical randomization/blinding.
3. **Ungrounded or vague claims**: Baseline reviews often write "statistical methods are questionable" without citing a section, table, or quote. Every finding here is tied to stable source locators (`source_id`, `page`, `section_id`, `paragraph_id`, `table_id`, `line_start`) and verified by `review_grounding_verify.py`, which fails the audit if a quote, locator, or reported statistic does not exist in the indexed source.
4. **Budget exhaustion or contract drift**: Running Stage 2 with `--emit-draft-report` and `--emit-draft-result` writes an honest, contract-compliant checkpoint early in the 64-request / 900s Harbor window, while preserving `case_id` verbatim and mapping all `output_contract` fields.

---

## 5. Known Limitations & Boundaries

- **Offline / Source-Bounded Scope**: External literature citations not supplied inside `/input/` cannot be verified offline and are honestly flagged `[NEEDS_VERIFICATION]`.
- **Raw-Data-Dependent Checks**: Distributional tests (e.g., normality of residuals, proportional hazards, full reproducibility of complex hierarchical models) cannot be mathematically re-estimated unless raw tabular data and analysis code are provided in `/input/`.
- **Complex Multi-Line / Graphical Statistical Outputs**: Figures rendered purely as raster images (e.g., Kaplan-Meier curves or forest plots without accompanying tables) require visual inspection or OCR; unextracted regions are flagged `[UNREADABLE]`.
- **GRIM Applicability**: To prevent false positives on continuous measurements, GRIM checks trigger strictly when integer/Likert scale context is present with integer `2 <= N <= 99` and two-decimal means.
- **Not a Substitute for Domain Judgment**: Deterministic checks catch arithmetic, distributional, and structural errors reliably, while Stage 3 qualitative reasoning remains essential for nuanced causal identification, measurement validity, and domain-specific clinical/scientific relevance.

---

## 6. Reusing the Rubric, Templates, and Scripts

- **Adapt the Checklist**: Edit or extend `resources/stat_review_rubric.json` to add journal-specific or discipline-specific checks without modifying script code.
- **Reuse the Templates**: Copy sections from `resources/review_templates.md` for clinical (CONSORT), observational (STROBE), ML (TRIPOD+AI), bench/animal (ARRIVE), or meta-analysis (PRISMA) peer reviews.
- **Embed as a CI / Pre-Submission Gate**: Run the three scripts in sequence on LaTeX or Markdown manuscript drafts before journal submission to catch statcheck mismatches, CI contradictions, and `k/N` percentage typos automatically.
