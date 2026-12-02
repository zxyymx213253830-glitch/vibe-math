# `math-formula-parser-verifier` — Formula Parsing & Mathematical Reasoning Skill

A self-contained, deterministic Agent Skill package for parsing, grounding, auditing, and verifying mathematical formulas and derivations in scientific papers (Publisher JATS/MathML XML, PDF, TeX, Markdown, tabular datasets, and formula images).

Designed to address four recurring baseline-Agent failure modes in scientific reading:
1. **Structural distortion in raw XML/PDF formulas** — solved via a recursive Presentation MathML-to-LaTeX parser (`mfrac`, nested `msub`/`msup`/`msubsup`, `mtable`/piecewise cases, Greek symbols) plus column-aware PDF extraction and CID/PUA/`\ufffd` glyph-corruption detection with automatic PNG crop rendering.
2. **Ungrounded or conflated symbol tables** — solved via automatic first-definition mining, explicit provenance tiers (`explicit_in_source`, `context_inferred`, `domain_convention`, `not_reported`), undefined-symbol detection, and overloaded-symbol flagging.
3. **Unchecked derivation jumps & hidden assumptions** — solved via atomic `step_i -> step_{i+1}` symbolic/numerical verification (algebra, rearrangement, differentiation, integration, substitution, asymptotic approximation, inequalities) with counterexample witnesses and AST-level `[ASSUMPTION_UNSTATED]` scanning.
4. **Silent hallucination on missing objects or wrong units** — solved via exact 7-SI dimensional homogeneity checking (`M, L, T, I, Theta, N, J`), zero-fill refusal on missing numerical inputs, evidence-sufficiency ceilings (`partial`/`insufficient_evidence` when formulas or raw data are genuinely absent), and a strict grounding gatekeeper auditing `result.json` back against indexed sources.

---

## Package Structure

```text
submission/
├── SKILL.md                           # Harbor Skill definition, runtime contract, 4-stage CLI workflow, exception table
├── README.md                          # Installation, dependency matrix, quickstart, limitations, reuse guide
├── GITHUB_URL.txt                     # Public repository reference URL
├── scripts/
│   ├── formula_extract_index.py       # Script 1: Multi-format XML/MathML/PDF/TeX/MD/CSV/JSON formula & context indexer
│   ├── math_verify_engine.py          # Script 2: Symbolic/AST equivalence, derivation, 7-SI dimensional, numeric & symbol auditor
│   └── math_grounding_verify.py       # Script 3: Final result.json & report grounding + Harbor output_contract gatekeeper
├── resources/
│   ├── math_audit_rubric.json         # Reusable 5-dimension mathematical audit rubric & honesty marker spec
│   └── symbol_table_template.md       # Reusable human-readable equation breakdown & derivation audit template
└── examples/
    └── minimal_example.md             # Clearly labeled illustrative end-to-end inputs, CLI calls, and outputs
```

---

## Dependency Matrix & Graceful Degradation

All three CLI scripts run on **Python 3.8+ standard library alone** (`xml.etree.ElementTree`, `ast`, `fractions`, `math`, `json`, `re`, `csv`) and automatically accelerate when optional packages or system binaries are present:

| Component | Baseline (Required) | Optional Accelerators | Behavior When Optional Tool Is Missing |
|---|---|---|---|
| **Publisher XML & MathML** (`publisher-source.xml`, `source-formulas.xml`) | Python 3.8+ stdlib `xml.etree.ElementTree` | — | Full fidelity with zero external dependencies. |
| **PDF Text & 2-Column Reading Order** | — | `pymupdf` (`fitz`) -> `pdfplumber` -> `pypdf` -> `pdftotext` CLI | Cascades automatically down the chain; never crashes if all are absent (records `backend: "none"`). |
| **Corrupted / Scanned PDF Crops & OCR** | — | `pymupdf` or `pdftoppm` (crops); `tesseract` (OCR hint) | Still detects CID/PUA/`\ufffd` and low-text pages, flagging `[UNREADABLE]` even without crop/OCR tools. |
| **Symbolic Algebra, Calculus & Limits** | Safe stdlib `ast` evaluator + seeded multi-point numeric verifier + finite-difference / sequence limits | `sympy` (optional `numpy`, `scipy`) | Automatically falls back to `stdlib_ast_numeric` (also selectable via `--no-sympy`) and labels results transparently. |
| **7-SI Dimensional Analysis** | Python stdlib `fractions.Fraction` + `ast` | — | Exact rational exponents over `(M, L, T, I, Theta, N, J)` with zero external dependencies. |
| **Grounding & Contract Gatekeeper** | Python 3.8+ stdlib | — | Full fidelity with zero external dependencies. |

### Optional Installation (Local Workstation)

```bash
pip install sympy numpy scipy pymupdf pypdf
# Optional CLI utilities (Debian/Ubuntu):
# sudo apt-get install poppler-utils tesseract-ocr
```

---

## Quickstart (Harbor or Local Execution)

```bash
# 1. Extract & index all actual input files (XML/MathML, PDF, TeX, MD, CSV, JSON)
python3 /skills/weekly-skill/scripts/formula_extract_index.py \
  --input-dir /input \
  --work-dir /app/work \
  --render-crops \
  --max-crop-pages 6

# 2. Bootstrap a verification specification from the extracted formula index
python3 /skills/weekly-skill/scripts/math_verify_engine.py \
  --formula-index /app/work/formula_index.json \
  --bootstrap-spec /app/work/verify_spec.json

# 3. (After populating derivation steps, dimensions, and grounded numerical checks in verify_spec.json)
python3 /skills/weekly-skill/scripts/math_verify_engine.py \
  --spec /app/work/verify_spec.json \
  --formula-index /app/work/formula_index.json \
  --out /app/work/math_verify.json

# 4. Audit /app/output/result.json and /app/output/formula_report.md before submission
python3 /skills/weekly-skill/scripts/math_grounding_verify.py \
  --case /input/case.json \
  --formula-index /app/work/formula_index.json \
  --verify-report /app/work/math_verify.json \
  --result /app/output/result.json \
  --report /app/output/formula_report.md \
  --out /app/work/grounding_audit.json \
  --strict
```

---

## Known Limitations & Boundaries

- **Pure-stdlib fallback (`--no-sympy`)** verifies identities and calculus transitions via seeded numerical spot-checks and finite differences rather than symbolic proof; it transparently reports `backend: "stdlib_ast_numeric"` and `PASS_NUMERICAL_ONLY` where appropriate.
- **Advanced abstract notation** (non-commutative operator algebras, Einstein index contractions, PDE weak formulations, or custom LaTeX macros defined only in an external `.sty` file) cannot be reduced by scalar algebra alone; Script 2 flags them `UNVERIFIED` rather than fabricating a false `PASS`.
- **Image-only or severely corrupted PDF equations** cannot be deterministically reconstructed by text parsing alone; Script 1 flags them `[UNREADABLE]` and renders PNG crops for human/vision inspection.
- **Missing source objects** (papers reporting only aggregate metrics without explicit formulas or raw per-item data) strictly trigger `partial` or `insufficient_evidence` rather than formula reverse-engineering.

---

## Reusing Assets Outside This Challenge

- **`scripts/formula_extract_index.py`**: Standalone MathML/JATS & PDF formula extractor usable on any PMC/arXiv paper directory.
- **`scripts/math_verify_engine.py`**: Reusable CLI calculator & auditor for checking physics/engineering derivations, unit consistency, and numerical claims in JSON specs.
- **`scripts/math_grounding_verify.py`**: Reusable hallucination gatekeeper for any structured JSON report referencing source equations, pages, quotes, and numbers.
- **`resources/math_audit_rubric.json`** & **`resources/symbol_table_template.md`**: Drop-in review rubric and Markdown report template for peer review, lab reading groups, and automated paper auditing pipelines.
