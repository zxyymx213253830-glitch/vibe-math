---
name: math-formula-parser-verifier
description: >-
  Deterministic scientific formula parsing, symbol-provenance grounding, step-by-step
  derivation auditing, 7-SI dimensional homogeneity checking, numerical/limiting-case
  verification, and anti-hallucination grounding for research papers (Publisher XML/MathML,
  PDF, TeX, Markdown, tables, and formula images). Enforces honest reporting of missing
  formulas, raw data, unstated assumptions, and unreadable glyphs.
---

# Formula Parsing & Mathematical Reasoning Skill (`math-formula-parser-verifier`)

## 1. Purpose & Core Scientific Pillars

This Skill equips an Agent to convert raw scientific materials into auditable, source-grounded mathematical analyses across four core pillars:

1. **Structural Recognition Fidelity (认得准)**: Faithfully reconstructs display/inline equations, nested fractions, sub/superscripts, Greek letters, matrices, piecewise functions, bracket hierarchy, and equation IDs from Publisher XML/MathML (`publisher-source.xml`, `source-formulas.xml`), PDFs, TeX, or Markdown—never losing terms or misaligning scripts.
2. **Grounded Symbol & Variable Tables (讲得清)**: Maps every symbol to its definition, unit/SI dimension, domain/range, and first-definition locator (`source_id`, `page`/`section_id`/`paragraph_id`, verbatim quote), strictly separating `explicit_in_source`, `context_inferred`, `domain_convention`, and `[NOT_REPORTED]`, while flagging undefined or overloaded symbols.
3. **Auditable Step-by-Step Derivations (推得顺)**: Decomposes derivations into inspectable `step_i -> step_{i+1}` transitions with cross-equation dependency IDs (`depends_on`), stated approximations/boundary conditions, and automated `[ASSUMPTION_UNSTATED]` hazard detection (denominators `!= 0`, log arguments `> 0`, real radicands `>= 0`, inverse-trig bounds).
4. **Deterministic Verification (算得回)**: Verifies algebraic identities, calculus steps (differentiation/integration), asymptotic approximations, inequalities, limiting cases, exact 7-SI dimensional homogeneity (`M, L, T, I, Theta, N, J`), and numerical substitutions—surfacing exact counterexample witnesses for sign errors, factor errors, unit mismatches, or order-of-magnitude discrepancies.

---

## 2. Harbor Runtime Contract (Mandatory)

- **Skill location**: `/skills/weekly-skill`
  - Scripts: `/skills/weekly-skill/scripts/formula_extract_index.py`, `/skills/weekly-skill/scripts/math_verify_engine.py`, `/skills/weekly-skill/scripts/math_grounding_verify.py`
  - Reusable resources: `/skills/weekly-skill/resources/math_audit_rubric.json`, `/skills/weekly-skill/resources/symbol_table_template.md`
- **Actual runtime inputs**: `/input/case.json`, `/input/task.md`, and all actual files under `/input/` (e.g., `/input/artifacts/publisher-source.xml`, `/input/artifacts/source-formulas.xml`, PDFs without any pre-extracted answer layer, TeX/MD/TXT, CSV/JSON tables, images). **Always read actual files; never guess paper domain or math objects from filenames or old topic labels.**
- **Working directory**: `/app/work` (store `case_brief.json`, `formula_index.json`, `verify_spec.json`, `math_verify.json`, `grounding_audit.json`, and rendered PDF crops in `/app/work/crops/`).
- **Final deliverables**: `/app/output/`, including:
  - `/app/output/result.json`: MUST include exact verbatim `case_id` from `/input/case.json`, EVERY field required by `output_contract`, plus honest `status`, `sources`, `uncertainty`, and `change_records`.
  - `/app/output/formula_report.md`: human-readable formula breakdown, grounded symbol table, derivation audit, and numerical verification log (following `/skills/weekly-skill/resources/symbol_table_template.md`).
  - If an editable Office/slide/diagram/LaTeX visual artifact is requested, also render a real PDF/PNG preview under `/app/output/` for visual inspection.
- **Execution budget & early checkpointing**: Maximum **64 model requests**, **900 seconds**, **16384 tokens/response** (including reasoning). Write an honest schema-valid checkpoint `/app/output/result.json` by **Stage 2** (before request 15), then refine incrementally so a valid deliverable always exists.

---

## 3. Input-Branch Discipline (Critical)

Inspect `evidence_sufficiency` in `/app/work/case_brief.json` immediately after Stage 1 and follow the matching branch:

- **Branch A — Publisher XML + MathML Formula Catalog (`publisher-source.xml` + `source-formulas.xml`)**:
  - Treat `source-formulas.xml` strictly as a raw MathML node catalog preserving fractions, sub/superscripts, and source `@id`s—it is **not** a linearized answer or derivation.
  - Script 1 automatically parses Presentation MathML into canonical LaTeX and cross-links every formula `@id` to its exact `section_id`, `paragraph_id`, surrounding definitions, and assumptions in `publisher-source.xml`.
- **Branch B — PDF / TeX / Markdown / Image Inputs**:
  - Script 1 uses a column-aware backend cascade (`pymupdf -> pdfplumber -> pypdf -> pdftotext`), checks every page and equation for CID/PUA/`\ufffd` glyph corruption, and renders PNG crops (`/app/work/crops/`) for corrupted or scanned pages.
  - Never guess past corrupted symbols: inspect rendered crops if visual inspection is available, otherwise preserve `[UNREADABLE]` and specify the exact page/crop for human takeover.
- **Branch C — Genuine Missing-Object Snapshot (No Explicit Formulas or No Raw Recomputable Data)**:
  - When `evidence_sufficiency.status_guidance == "partial_or_insufficient_evidence_required"` (e.g., a snapshot containing summary metrics and study conditions but zero explicit formula representations, zero per-item predictions, and zero raw recomputable data):
    - Audit and cite all explicitly reported metrics, tables, and experimental conditions with exact locators.
    - For any requested formula derivation or raw recomputation that depends on missing objects, set `status` to `"partial"` or `"insufficient_evidence"` and explicitly mark missing pieces `[MISSING_IN_SOURCE]` / `[INSUFFICIENT_EVIDENCE]`.
    - **NEVER reverse-engineer unstated formulas from summary metrics and NEVER substitute `0` for unknown or unreported variables.**

---

## 4. Mandatory 4-Stage Workflow & Runnable CLI Commands

### Stage 1 — Preflight, Multi-Format Extraction & Evidence Profiling (Requests 1–4)

Run Script 1 to inspect `/input/case.json`, `/input/task.md`, and every actual file in `/input/`:

```bash
python3 /skills/weekly-skill/scripts/formula_extract_index.py \
  --input-dir /input \
  --work-dir /app/work \
  --render-crops \
  --max-crop-pages 6
```

*(Add `--ocr-fallback` if scanned pages/images are present and `tesseract` is reported available in `case_brief.json`.)*

Read `/app/work/case_brief.json` and `/app/work/formula_index.json`:
1. Record verbatim `case_id` and every required field in `required_contract_fields`.
2. Check `evidence_sufficiency.status_guidance` to classify Branch A, B, or C.
3. Review extracted `equations` (`eq_id`, `xml_id`, `equation_number`, `latex`, `readability`, `locator`), `symbol_glossary_candidates`, and `reported_metrics`.

### Stage 2 — Bootstrap Verification Spec & Early Honest Checkpoint (Requests 5–14)

Bootstrap a starter verification specification from the extracted formula index:

```bash
python3 /skills/weekly-skill/scripts/math_verify_engine.py \
  --formula-index /app/work/formula_index.json \
  --bootstrap-spec /app/work/verify_spec.json
```

Enrich `/app/work/verify_spec.json` directly from the indexed paper context:
- **`symbol_table`**: Fill `symbol`, `definition`, `units` (or `dimension`), `domain`, `provenance_tier` (`explicit_in_source` | `context_inferred` | `domain_convention` | `not_reported`), `locator`, and verbatim `quote` for `explicit_in_source` entries. Keep missing definitions/units as `[NOT_REPORTED]`.
- **`identity_checks`**: Add `{"id", "eq_id", "lhs", "rhs", "assumptions"}` for identities to verify.
- **`derivations`**: Break each key derivation into atomic steps `[{"step_id", "expression", "operation", "target_var", "substitutions", "assumptions", "depends_on"}]`. Supported operations: `algebraic_equiv`, `rearrange`, `differentiate`, `integrate`, `substitute`, `approximate`, `inequality`.
- **`dimensional_checks`**: Add `{"id", "eq_id", "expression", "symbol_dimensions"}` using SI unit strings (`"m/s^2"`, `"kg*m^2/s^2"`, `"J/(mol*K)"`, `"1"`) or 7-SI exponent dicts (`{"M": 1, "L": 2, "T": -2}`).
- **`numerical_checks`**: Add `{"id", "eq_id", "expression", "inputs", "expected_value", "tolerance_rel", "units"}` using **only** grounded values from the source (never fabricate inputs or zero-fill unknowns!).
- **`limiting_checks`**: Add `{"id", "eq_id", "expression", "variable", "point", "direction", "expected_limit", "assumptions"}`.

**Early Checkpoint Rule**: Immediately write an initial schema-valid `/app/output/result.json` containing `case_id`, all `output_contract` fields, honest `status: "partial"`, initial `sources`, `uncertainty`, and `change_records` before proceeding to deep verification.

### Stage 3 — Deterministic Symbolic, Dimensional, Numerical & Symbol Verification (Requests 15–26)

Execute Script 2 against `/app/work/verify_spec.json`:

```bash
python3 /skills/weekly-skill/scripts/math_verify_engine.py \
  --spec /app/work/verify_spec.json \
  --formula-index /app/work/formula_index.json \
  --out /app/work/math_verify.json
```

*(Script 2 uses SymPy automatically when installed and degrades cleanly to a pure-stdlib safe AST numeric + exact-rational 7-SI dimensional engine if SymPy is unavailable or `--no-sympy` is passed.)*

Inspect `/app/work/math_verify.json`:
- If a derivation step fails, inspect `witness` and `suspected_error_type` (`sign_mismatch`, `constant_factor_mismatch`, `algebraic_mismatch`). Verify whether the discrepancy came from our transcription or an actual error/missing step in the source paper—re-check the source XML/PDF before concluding!
- Review every `DIMENSIONAL_*` error, `ORDER_OF_MAGNITUDE_ERROR`, `DOMAIN_ERROR`, `INSUFFICIENT_INPUTS`, `UNDEFINED_SYMBOL`, `OVERLOADED_SYMBOL`, and `[ASSUMPTION_UNSTATED]` hazard. Record all genuine findings transparently in `/app/output/result.json` and `/app/output/formula_report.md`.

### Stage 4 — Final Deliverable Assembly & Strict Grounding Audit Gate (Requests 27–40)

1. Update `/app/output/result.json` with verified equations, grounded symbol table, derivation audit, dimensional/numerical/limiting results, honest final `status`, `sources`, `uncertainty`, and `change_records`.
2. Write `/app/output/formula_report.md` using `/skills/weekly-skill/resources/symbol_table_template.md`.
3. Run Script 3 in `--strict` mode to enforce zero hallucinations and full `output_contract` compliance:

```bash
python3 /skills/weekly-skill/scripts/math_grounding_verify.py \
  --case /input/case.json \
  --formula-index /app/work/formula_index.json \
  --verify-report /app/work/math_verify.json \
  --result /app/output/result.json \
  --report /app/output/formula_report.md \
  --out /app/work/grounding_audit.json \
  --strict
```

4. Read `/app/work/grounding_audit.json`. Fix EVERY `ERROR` (such as `CASE_ID_MISMATCH`, `MISSING_OUTPUT_CONTRACT_FIELD`, `HALLUCINATED_EQ_ID`, `INVALID_PAGE_LOCATOR`, `UNGROUNDED_QUOTE`, `UNGROUNDED_NUMERIC_CONSTANT`, `UNFLAGGED_UNREADABLE_EQUATION`, `OVERCLAIMED_STATUS_ON_MISSING_OBJECTS`, or `VERIFICATION_CONTRADICTION`) and re-run Script 3 until `overall_status` is `PASS` (or `PASS_WITH_WARNINGS` with all warnings honestly explained in `uncertainty`).

---

## 5. Honesty Markers & Symbol Provenance Standards

| Marker / Tier | Mandatory Usage Rule |
|---|---|
| `[UNREADABLE]` | Corrupted CID/PUA/`\ufffd` glyphs, blurry/truncated scan, or unverified image-only formula. Never guess characters. |
| `[NOT_REPORTED]` | Equation number, symbol definition, unit, domain, parameter value, or intermediate step absent from source. |
| `[ASSUMPTION_UNSTATED]` | Mathematical step relies on an unstated domain/regularity condition (`D != 0`, `log(>0)`, `sqrt(>=0)`, convergence, invertibility). |
| `[MISSING_IN_SOURCE]` | Required scientific object (explicit formula, raw dataset, per-item prediction) does not exist in `/input/`. |
| `[INSUFFICIENT_EVIDENCE]` | Derivation or recomputation blocked by missing source objects/inputs; status must be `partial` or `insufficient_evidence`. |
| `[UNVERIFIED]` | Symbolic/numerical check could not converge or could not be parsed deterministically. |
| `explicit_in_source` | Symbol defined verbatim in source; **must** carry a valid locator and verbatim quote. |
| `context_inferred` | Symbol meaning deduced from nearby equations/tables/captions; **must** carry supporting locator. |
| `domain_convention` | Standard disciplinary notation not redefined in text; **must not** be mislabeled as verbatim source text. |

---

## 6. Exception & Boundary Handling Table

| Failure / Edge Case | Detection Mechanism | Mandatory Action & Recovery |
|---|---|---|
| **Corrupted PDF glyphs (`cid:N`, PUA, `\ufffd`) or scanned page** | Script 1 `corruption_flags` & `readability: "unreadable"` | Render PNG crop into `/app/work/crops/`; inspect visually if possible or mark `[UNREADABLE]`, set status `partial`/`unreadable`, and cite exact page & crop path for human takeover. |
| **Truncated formula / broken brackets** | Script 1 `unbalanced_brackets` & `readability: "degraded"` | Check publisher XML / next column / rendered crop; if genuinely truncated in source, report verbatim fragment + `[UNREADABLE]` for missing portion. |
| **Zero explicit formulas / missing raw data (e.g., summary-only paper)** | Script 1 `status_guidance: "partial_or_insufficient_evidence_required"` | Verify explicitly reported metrics & conditions with exact locators; set `status` to `partial` or `insufficient_evidence`; do **not** reverse-engineer formulas or zero-fill unknowns. |
| **Undefined or overloaded symbol** | Script 2 `UNDEFINED_SYMBOL` / `OVERLOADED_SYMBOL` | Report `[NOT_REPORTED]` for undefined symbols; list all conflicting definitions/units and equation scopes for overloaded symbols without silently merging them. |
| **Missing physical units** | Script 2 `INCOMPLETE_DIMENSIONS` | Report `missing_dimension_symbols` honestly; never silently assume a physical variable is dimensionless unless stated. |
| **Numerical domain error / no real solution / missing inputs** | Script 2 `DOMAIN_ERROR` / `INSUFFICIENT_INPUTS` | Report the exact domain violation (e.g. `log(-1)`, division by zero) or missing variable list; never replace missing inputs with `0`. |
| **SymPy / PDF / OCR backend missing** | Script 1 `capabilities` & Script 2 `backend` | Automatically fall back (`pymupdf -> pdfplumber -> pypdf -> pdftotext`; `sympy -> stdlib_ast_numeric`). Record active backend in `change_records` / `uncertainty`. |
| **Approaching request or time budget (`>= 48` requests or `>= 720s`)** | Agent budget tracking | Stop deep exploration immediately, finalize `/app/output/result.json` with `status: "partial"`, list unfinished equations/checks in `uncertainty`, and run Script 3 before exiting. |
