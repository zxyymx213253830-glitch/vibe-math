# Experimental Protocol Feasibility Auditor (`exp-feasibility-auditor`)

A self-contained, source-grounded Agent Skill package for **auditing experimental protocol feasibility** and performing **versioned candidate-plan reviews** (`versioned_feasibility_review`) across scientific protocols, prospective resource/price/booking contracts, and finite parameter domains.

## Why This Skill Exists

Experimental protocols frequently look sound on paper while failing on execution constraints scattered across equipment catalogs, pricing/lead-time tables, booking schedules, SOPs, and ethics/safety records. Baseline LLM reviews typically suffer from five failure modes:
1. Checking scientific plausibility while ignoring equipment, pricing, booking, and lead-time arithmetic.
2. Silently treating omitted parameters ("方案没写") as satisfied ("已满足").
3. Giving hand-waved cost/duration estimates or vague "建议进一步确认" verdicts without executable conditions.
4. Fabricating commercial vendor quotes, IRB/IACUC approvals, or pilot results not present in `/input/`.
5. Omitting file hashes and line/page/row locators, making independent audit and version-to-version reproducibility impossible.

`exp-feasibility-auditor` solves all five with a **deterministic 3-script Python CLI pipeline**, a reusable **7-axis / 16-check rubric**, and a **strict anti-fabrication grounding verifier**.

## Package Structure

```text
submission/
├── SKILL.md                                  # Harbor Agent operational protocol & runtime contract
├── README.md                                 # Installation, methodology, limits & reuse guide
├── GITHUB_URL.txt                            # Public GitHub repository link
├── scripts/
│   ├── feasibility_intake.py                 # Script 1: Multi-format intake, SHA-256 provenance, plan/contract indexer
│   ├── feasibility_audit_engine.py           # Script 2: Exact arithmetic, bounds/domains, power/MDE, FMEA & checkpointing
│   └── feasibility_grounding_verify.py       # Script 3: Strict locator, arithmetic, contract & anti-fabrication verifier
├── resources/
│   ├── feasibility_rubric.json               # Machine-readable 7-axis (16-check) rubric, 4-state matrix & verdict rules
│   └── feasibility_report_template.md        # Reusable Markdown feasibility audit report template
└── examples/
    └── minimal_example.md                    # Clearly labeled illustrative end-to-end example (NOT a formal case)
```

## Dependencies & Optional Accelerators

- **Required Baseline**: **Python 3.8+ standard library ONLY** (zero mandatory third-party packages; runs offline in minimal containers).
- **Optional Accelerators** (detected automatically at runtime with graceful stdlib fallback):

| Component | Baseline (Zero-Dep) | Optional Accelerators (Fallback Order) |
|---|---|---|
| PDF Extraction (`Script 1`) | Honest `[UNREADABLE]` diagnostic if no PDF tool exists | `pymupdf` (`fitz`) → `pdfplumber` → `pypdf` → `pdftotext` CLI |
| YAML Parsing (`Script 1`) | Built-in pure-Python YAML subset parser + JSON | `PyYAML` (`yaml.safe_load`) |
| Statistical Power & MDE (`Script 2`) | Pure-Python Acklam normal inverse + Cornish-Fisher $t$ + Johnson-Welch noncentral-$t$ approximation | `scipy.stats` exact noncentral-$t$ (`scipy.stats.nct`) |
| Verification (`Script 3`) | 100% Python stdlib | None needed |

Installation (no build step required):
```bash
# Harbor automatically mounts the submission directory at /skills/weekly-skill.
# For standalone local use, clone the repo and run scripts directly with Python 3.8+:
python3 --version
```

## Quickstart (3-Stage Deterministic Pipeline)

```bash
# Stage 1: Multi-format intake & source provenance indexing
python3 scripts/feasibility_intake.py \
  --input-dir /input \
  --case-json /input/case.json \
  --task-md /input/task.md \
  --out-index /app/work/feasibility_index.json \
  --out-brief /app/work/case_brief.json

# Stage 2: 7-axis quantitative audit, versioned plan diffing, draft report & early checkpoint
python3 scripts/feasibility_audit_engine.py \
  --index /app/work/feasibility_index.json \
  --rubric resources/feasibility_rubric.json \
  --template resources/feasibility_report_template.md \
  --out-audit /app/work/feasibility_audit.json \
  --out-md /app/output/feasibility_report.md \
  --init-checkpoint /app/output/result.json \
  --checkpoint-status partial_checkpoint

# Stage 3 (Agent refinement): Complete any case-specific output_contract fields & set status="completed"

# Stage 4: Strict grounding, arithmetic, contract & anti-fabrication verification
python3 scripts/feasibility_grounding_verify.py \
  --result-json /app/output/result.json \
  --index /app/work/feasibility_index.json \
  --audit /app/work/feasibility_audit.json \
  --case-json /input/case.json \
  --report-md /app/output/feasibility_report.md \
  --out-json /app/work/verification_report.json \
  --strict
```

## Methodology

1. **Seven-Axis Constraint Coverage (16 Atomic Checks)**:
   - `A1_hypotheses_and_variables`: Testable hypothesis, independent/dependent/control variables, quantitative readout criteria.
   - `A2_controls_and_validation`: Negative/positive/blank/baseline controls, QC gates, biological replicates, two-sample $t$-test power & Minimum Detectable Effect (MDE).
   - `A3_equipment_and_materials`: Exact mapping against organizer/lab catalogs into 4 canonical resource states (`available` / `已具备`, `outsourceable` / `可外协`, `needs_procurement` / `需采购`, `unavailable` / `不具备`) plus honest `unspecified` (`未说明`).
   - `A4_timeline_and_budget`: Exact combinatorial run expansion (`factors × levels × replicates × batches + controls`), pack-size ceiling cost rollups (`ceil(qty / pack_size) * pack_price`), booking rates, and DAG critical-path scheduling incorporating reagent lead times, booking queues, and uncleared ethics lead times.
   - `A5_parameter_domains_and_bounds`: Hardware limits (`max_temp_c`, `min_temp_c`, `max_rpm`, `vram_gb`, `max_walltime_h`, `max_pressure_bar`, `max_voltage_v`, `LOD`) + explicit finite parameter domain membership + tolerance provenance checks.
   - `A6_risks_and_contingency`: FMEA scoring (`Severity × Likelihood × Detectability = RPN`), single-point equipment failure detection, multi-pack lot-variation checks, quantified redesign options, and human stop-go escalation gates.
   - `A7_ethics_and_safety`: Automated trigger & status checking across human/IRB, animal/IACUC, biosafety/BSL, hazardous chemicals/EHS, and personal data/PIPL/GDPR without ever assuming approval from silence.
2. **Epistemic Discipline**:
   - Separates every output into `source_grounded_facts`, `planning_assumptions` (`[ASSUMED_FOR_ESTIMATE]`), and `missing_information_blockers` (`[NOT_REPORTED]`).
   - Calibrated 5-tier verdicts: `feasible`, `feasible_with_modifications`, `high_risk_conditional`, `infeasible`, `insufficient_information`.
   - Script 3 actively rejects fabricated vendor quotes, fabricated regulatory/IRB approvals, fabricated lab pilot outcomes, arithmetic rollup contradictions, broken locators, and non-actionable conditional verdicts.

## Limitations & Scope Boundaries

- **Prospective Audit Only**: Does not represent actual laboratory sign-off, binding commercial vendor quotes, institutional IRB/IACUC/biosafety approval, or measured future experimental responses.
- **No OCR Built into Stdlib**: Scanned image-only PDFs are detected cleanly (`missing_or_blank_pages` / `unreadable_files`) and marked `[UNREADABLE]` rather than guessed.
- **Statistical Power Approximation**: Evaluates standard two-sided two-sample $t$-test power and MDE; complex hierarchical/mixed-effects or survival designs should still be confirmed by a biostatistician (`[NEEDS_LAB_VERIFICATION]`).
- **Prose Extraction Assistance**: For heavily unstructured narrative PDFs, the Agent should inspect `case_brief.json` and supply a locator-grounded `--overrides` JSON to Script 2 so every nuanced dependency is audited deterministically.

## Reuse & Maintenance

- Adapt `resources/feasibility_rubric.json` thresholds (`budget_tight_utilization_ratio`, `min_acceptable_power`, `fmea_high_rpn`) for domain-specific labs (wet-lab biology, chemistry, materials, HPC/AI benchmarking) without touching script code.
- Reuse `resources/feasibility_report_template.md` directly for internal group pre-submission reviews, core facility intake checks, or grant feasibility appendices.
- Run `feasibility_grounding_verify.py --strict` as a CI gate on any agent-edited or human-edited feasibility report.
