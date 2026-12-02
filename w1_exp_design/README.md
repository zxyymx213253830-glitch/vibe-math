# Experiment Design & Optimization Skill (`w1_exp_design`)

A self-contained, deterministic Harbor Agent Skill that turns fixed research objectives, actual scientific input files, finite parameter domains, and prospective resource/price/booking contracts into **schedulable, mathematically verified, peer-reviewable experimental plans** (supporting both single-plan and 3-version `generate_and_revise_plan` workflows).

---

## 1. Why This Skill Adds Measurable Gain Over a Baseline LLM Agent

Baseline agents typically output textbook outlines ("prepare samples -> set controls -> measure -> analyze", "be careful") with hand-waved costs, missing positive/negative controls, out-of-range parameters, ungrounded literature baselines, or conflated planning assumptions vs observed lab facts. This skill replaces free-form guessing with a **3-script deterministic toolchain**:

| Failure Mode of Baseline Agent | Deterministic Fix Provided by This Skill |
|---|---|
| Misses hidden constraints inside PDF/CSV/YAML/JSON contracts | **Script 1 (`exp_intake_constraints.py`)** indexes every file under `/input/` with exact locators (`file:L#`, `page_N:pM`, `file#json.path`, `file:row_N`), finite domains, prospective pricing/booking contracts, numeric ledger, and explicit `[MISSING_IN_SOURCE]` alerts. |
| Hand-waves DOE run matrices, sample sizes, pack rounding, or schedules | **Script 2 (`doe_power_optimizer.py`)** generates seeded DOE matrices (Full Factorial, Fractional Factorial, Taguchi `L4/L8/L9/L12/L16/L16b/L27`, Maximin LHS, Face-Centered/Rotatable CCD, Box-Behnken, RCBD, Williams Crossover), exact noncentral-t/F & two-proportion power calculations, reagent overage + integer pack-ceiling costs, equipment slot-rounded bookings, critical-path DAG makespan, and FMEA RPN scoring. |
| Fails multi-version `generate_and_revise_plan` tradeoffs | **Script 2** evaluates multiple candidate plan versions (`v1`/`v2`/`v3`) side-by-side and outputs deterministic comparison tables + `auto_change_records`. |
| Hallucinates baseline numbers, vendor quotes, safety approvals, or breaks `output_contract` | **Script 3 (`protocol_grounding_verify.py`)** audits `/app/output/result.json` & `/app/output/experimental_plan.md` across 8 hard gates: verbatim `case_id` + `output_contract`, epistemic separation, numeric provenance against `/input/`, arithmetic parity against `doe_plan.json`, finite-domain compliance, control completeness, anti-fabrication scanning, and version changelog checks. |

---

## 2. Package Layout

```text
submission/
├── SKILL.md                                 # Harbor Agent Skill instructions & runtime contract
├── README.md                                # Documentation, dependency matrix, methodology & reuse guide
├── GITHUB_URL.txt                           # Public GitHub repository link
├── scripts/
│   ├── exp_intake_constraints.py            # Script 1: Multi-format intake & constraint/numeric indexer
│   ├── doe_power_optimizer.py               # Script 2: Deterministic DOE, power, arithmetic & FMEA engine
│   └── protocol_grounding_verify.py         # Script 3: 8-gate grounding, arithmetic & anti-fabrication auditor
├── resources/
│   ├── exp_design_checklist.json            # Reusable cross-discipline experimental design checklist
│   └── protocol_template.md                 # Reusable executable protocol & FMEA contingency template
└── examples/
    └── minimal_example.md                   # Clearly labeled illustrative end-to-end walkthrough
```

---

## 3. Installation & Dependency Matrix

No external package installation is required—the entire 3-script toolchain runs on **Python 3.8+ standard library alone** (`math`, `json`, `csv`, `re`, `random`, `zipfile`, `xml.etree.ElementTree`, `collections`, `argparse`).

| Component | Baseline Requirement | Optional Accelerations (Auto-Detected) | Graceful Fallback if Absent |
|---|---|---|---|
| Script 1 (`exp_intake_constraints.py`) | Python 3.8+ stdlib | `pymupdf` (`fitz`), `pdfplumber`, `pypdf`, `pdftotext` CLI, `pyyaml` | Built-in indentation YAML fallback parser; cascading PDF fallback ending in honest `[UNREADABLE_PDF]` flag without crashing; stdlib XML extraction for `.docx`/`.xlsx`. |
| Script 2 (`doe_power_optimizer.py`) | Python 3.8+ stdlib | None required (`numpy`/`scipy` unnecessary) | Exact pure-Python Acklam normal PPF, Lentz continued-fraction incomplete beta, Lenth AS 243 noncentral-t series, and Poisson-weighted noncentral-F series (matching `scipy.stats` to `< 1e-11`). |
| Script 3 (`protocol_grounding_verify.py`) | Python 3.8+ stdlib | None required | 100% stdlib deterministic auditing. |

To verify installation locally (using `-B` to keep the directory free of `__pycache__`):

```bash
python3 -B scripts/exp_intake_constraints.py --help
python3 -B scripts/doe_power_optimizer.py --help
python3 -B scripts/protocol_grounding_verify.py --help
```

---

## 4. Quickstart (Harbor Runtime Paths)

```bash
# 1. Index all actual files under /input/ -> /app/work/constraint_index.json & case_brief.json
python3 /skills/weekly-skill/scripts/exp_intake_constraints.py \
  --input-dir /input \
  --work-dir /app/work

# 2. (Optional) Generate a pre-populated design_spec.json starter template
python3 /skills/weekly-skill/scripts/doe_power_optimizer.py \
  --constraint-index /app/work/constraint_index.json \
  --template /app/work/design_spec.json

# 3. After populating /app/work/design_spec.json (single or {"versions": [v1, v2, v3]}),
#    compute exact DOE matrix, power/sample size, resource/booking/DAG schedule, and FMEA
python3 /skills/weekly-skill/scripts/doe_power_optimizer.py \
  --spec /app/work/design_spec.json \
  --constraint-index /app/work/constraint_index.json \
  --out /app/work/doe_plan.json \
  --plan-csv /app/output/doe_runs.csv

# 4. After drafting /app/output/result.json and /app/output/experimental_plan.md,
#    run the 8-gate grounding, arithmetic, anti-fabrication, and contract verifier
python3 /skills/weekly-skill/scripts/protocol_grounding_verify.py \
  --result /app/output/result.json \
  --case-json /input/case.json \
  --constraint-index /app/work/constraint_index.json \
  --doe-plan /app/work/doe_plan.json \
  --protocol-md /app/output/experimental_plan.md \
  --out /app/work/verification_report.json
```

---

## 5. Scientific & Mathematical Methodology

1. **Source-Grounded Constraint Extraction**: Assigns stable locators (`file:Lstart-Lend`, `file#page_N:pM`, `file#json.path`, `file:row_N`) to every extracted domain, ceiling, prospective price/booking contract, and numeric token.
2. **Exact Power & Sample-Size Mathematics**:
   - **Two-sample t-test & Paired t-test**: Exact two-sided/one-sided power via noncentral Student-t CDF (`nct_cdf`, Lenth AS 243 Poisson-Beta series) with exact Student-t critical quantiles (`t_ppf`), allocation ratio, attrition inflation (`ceil(n / (1 - attrition))`), and `0.8x / 1.0x / 1.25x` effect-size sensitivity sweep.
   - **One-way ANOVA**: Exact noncentral-F CDF (`ncf_cdf`, Poisson-weighted regularized incomplete beta series) from Cohen's `f` or explicit group means + SD.
   - **Two-proportion z-test**: Pooled-null / unpooled-alternative z-power with exact discrete sample-size search.
   - All parameters lacking a verified locator in `constraint_index.json` are automatically tagged `[ASSUMED_FOR_PLANNING]`.
3. **Verifiable DOE Catalog**:
   - Full factorial, Fractional factorial / verified pairwise-orthogonal Taguchi arrays (`L4`, `L8`, `L9`, `L12`, `L16`, `L16b`, `L27`), Maximin Latin Hypercube Sampling (`lhs`), Central Composite Design (`ccd`, defaulting to `face_centered` to stay inside hard hardware bounds), Box-Behnken (`box_behnken`), Randomized Complete Block Design (`rcbd`), and Williams / Latin-square Crossover (`crossover`).
   - Computes Pearson correlation between randomized `run_order` and each numeric factor to warn on time-drift confounding (`|r| > 0.35`).
4. **Prospective Contract Arithmetic & Critical-Path Scheduling**:
   - Computes `total_units = treatment_units + control_units`, reagent consumption with overage/dead-volume multiplier and integer pack rounding (`ceil(adj_qty / pack_size)`), equipment batch counts + setup/teardown + slot-granularity rounding, and topological longest-path DAG makespan (`ES`, `EF`, critical path, parallel hours saved).
5. **FMEA & Anti-Fabrication Verification**:
   - Scores `RPN = severity * likelihood * detectability` (1–5 scales) and verifies every failure mode carries `trigger_metric`, `mitigation`, `abort_criteria`, and `fallback_path`.
   - Scans deliverables to catch fabricated lab measurements, formal vendor quotes, granted IRB/IACUC/EHS approvals, and ungrounded baseline numbers while properly honoring negated disclaimers and cited `/input/` facts.

---

## 6. Applicability, Limitations & Non-Goals

- **Applicable to**: Wet-lab biology/chemistry/materials protocols, analytical chemistry/instrumentation methods, engineering/hardware parameter sweeps, and computational/simulation DOE studies under explicit resource/time/domain constraints.
- **Limitations**:
  - Does not perform OCR natively inside Script 1 (flags scanned/garbled PDFs as `[UNREADABLE_OR_SCANNED_PAGE]` so the host environment's OCR/rendering tools can be invoked honestly).
  - Power calculations assume parametric normality/homoscedasticity (t-test / ANOVA) or normal approximation (two-proportion z-test); skewed, censored, survival, or complex mixed-effects longitudinal designs should note this limitation in `uncertainty` and request biostatistician review.
  - Does **not** replace human EHS, biosafety, IRB, IACUC, procurement, or facility booking approval.

---

## 7. Reusing Ecosystem Resources

Both files under `resources/` are designed to be reused independently outside Harbor:
- [`resources/exp_design_checklist.json`](resources/exp_design_checklist.json): Machine-readable 6-element peer-review & readiness checklist (JSON) that can be integrated into any lab QA gate or agent prompt.
- [`resources/protocol_template.md`](resources/protocol_template.md): Ready-to-fill Markdown SOP, DOE, schedule, FMEA, and sign-off template for researchers and lab teams.
