# Scientific Code Generation, Reproducible Execution & Grounding Skill (`sci-code-repro-exec`)

A self-contained, zero-third-party-dependency Agent Skill for **scientific data analysis code generation, environment probing, deterministic execution, silent-error defense, and strict output verification**.

## 1. Repository Layout

```text
submission/
├── SKILL.md                                # Core Agent instructions & Harbor runtime contract
├── README.md                               # Usage, environment matrix, methodology & reuse guide
├── GITHUB_URL.txt                          # Public GitHub repository link
├── scripts/
│   ├── sci_env_data_intake.py              # Script 1: Environment, contract, tabular & SQLite intake
│   ├── repro_exec_runner.py                # Script 2: Static AST audit, deterministic runner & checkpointing
│   └── sci_code_grounding_verify.py        # Script 3: Independent strict grounding & contract verifier
├── resources/
│   ├── sci_code_rubric.json                # Machine-readable scientific coding & silent-error rubric
│   └── analysis_script_template.py         # Stdlib-safe starter template for reproducible CLI analysis
└── examples/
    └── minimal_example.md                  # Illustrative synthetic end-to-end walkthrough
```

## 2. Installation & Runtime Dependency Matrix

All three Skill CLI scripts run on **pure Python 3.8+ standard library** (zero external installations required). Optional scientific accelerators are probed automatically by `sci_env_data_intake.py` without slow eager imports and without crashing when absent:

| Component / Package | Role | Required? | Automatic Fallback When Absent |
|---|---|---|---|
| Python 3.8+ stdlib (`csv`, `json`, `sqlite3`, `ast`, `math`, `xml`, `zipfile`) | Intake, SQLite read-only inspection, XLSX XML parsing, NPY header parsing, AST audit, subprocess execution, verification | **Required** | Baseline guaranteed in Harbor containers |
| `numpy` | Vectorized numerical computing & linear algebra | Optional | Pure stdlib `math` / list comprehensions |
| `scipy` | Hypothesis tests (Shapiro-Wilk, Levene, Welch t, Mann-Whitney), optimization | Optional | Exact stdlib / `numpy` formulas or seeded permutation tests |
| `pandas` | DataFrame cleaning & grouped aggregation | Optional | Stdlib `csv.DictReader` + `sqlite3` SQL aggregations |
| `matplotlib` | Headless (`MPLBACKEND=Agg`) PNG/PDF scientific plotting | Optional | Document plotting limitation cleanly (`[DEPENDENCY_UNAVAILABLE]`) or export SVG/tabular data |
| `sympy` | Symbolic algebra & analytical-limit derivations | Optional | Numerical finite-difference / identity checks |
| `scikit-learn` / `statsmodels` / `torch` | Statistical modeling & ML (must pass `random_state` / `manual_seed`) | Optional | Closed-form OLS / `numpy` linear algebra |
| `pyarrow` | Native `.parquet` schema & row profiling | Optional | Magic-byte check + honest `metadata_only_requires_pyarrow_or_pandas` status |

### Harbor Installation
The platform installs this Skill directory to `/skills/weekly-skill/`. For standalone local reuse, point commands to `<skill_root>/scripts/`.

## 3. Quickstart (Full 3-Script Pipeline)

```bash
# 1. Probe environment, case contract, data dictionary, CSV/XLSX/NPY, and SQLite (read-only)
python3 -B /skills/weekly-skill/scripts/sci_env_data_intake.py \
  --input-dir /input \
  --out-dir /app/work

# 2. Initialize Stage-2 honest early checkpoint in /app/output/result.json
python3 -B /skills/weekly-skill/scripts/repro_exec_runner.py \
  --init-checkpoint /app/output/result.json \
  --case-brief /app/work/case_brief.json

# 3. Author or adapt /app/work/analyze.py (see resources/analysis_script_template.py),
#    then statically audit, execute cleanly, and prove 2-run bit-identical determinism
python3 -B /skills/weekly-skill/scripts/repro_exec_runner.py \
  --script /app/work/analyze.py \
  --script-args "--input-dir /input --output-dir /app/output --seed 42" \
  --input-index /app/work/env_data_index.json \
  --watch-dir /app/output \
  --manifest /app/work/exec_manifest.json \
  --seed 42 \
  --timeout 180 \
  --check-determinism

# 4. Assemble final /app/output/result.json & /app/output/report.md, then run strict verifier
python3 -B /skills/weekly-skill/scripts/sci_code_grounding_verify.py \
  --case-json /input/case.json \
  --input-index /app/work/env_data_index.json \
  --exec-manifest /app/work/exec_manifest.json \
  --result-json /app/output/result.json \
  --output-dir /app/output \
  --report /app/output/report.md \
  --out-report /app/work/verify_report.json \
  --require-determinism \
  --strict
```

## 4. Scientific Reproducibility & Anti-Silent-Error Methodology

Most scientific coding failures in AI agents are not crashes — they are **silent errors** ("runs cleanly, computes the wrong thing") or **unverified claims** (fabricated metrics after a failed run). This Skill closes those gaps via four interlocking mechanisms:

1. **Read-Only Multi-Format Profiling Before Code Generation (`sci_env_data_intake.py`)**:
   - Opens SQLite databases strictly with `file:<uri>?mode=ro` to extract DDL, primary/foreign keys, exact row counts, exact duplicate row counts, NULL/empty-string counts, and mixed SQLite storage types.
   - Profiles CSV/TSV/XLSX/JSON/NPY files for missing sentinels (`NA`, `N/A`, `NaN`, `null`, `-`, `?`), non-finite tokens, exact duplicate rows, unit-annotated headers, whitespace in headers, and IQR outliers — surfacing traps *before* a single line of analysis code is written.
2. **Pre-Execution Static AST Safety Audit (`repro_exec_runner.py`)**:
   - Blocks syntax errors, headless-breaking `plt.show()` calls, unsafe/destructive calls (`os.system`, `shutil.rmtree`, `eval`, `exec`, `pickle.load`), and hardcoded-answer bypasses that write outputs without reading `/input/`.
   - Flags unseeded RNGs, `sklearn` calls missing `random_state`, suspicious `.fillna(0)` / `nan_to_num()`, silent `except: pass`, hardcoded host paths, and non-read-only SQLite connections.
3. **Controlled Execution + Input Immutability + Dual-Run Determinism (`repro_exec_runner.py`)**:
   - Executes target scripts with `-B`, `MPLBACKEND=Agg`, `PYTHONHASHSEED`, single-threaded BLAS/OpenMP (`OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1`, `MKL_NUM_THREADS=1`), and `SOURCE_DATE_EPOCH`.
   - Re-hashes `/input/` after execution to prove zero input mutation.
   - With `--check-determinism`, executes a second independent run and compares SHA-256 hashes of every created/modified artifact and stdout.
4. **Independent Grounding & Anti-Fabrication Verifier (`sci_code_grounding_verify.py`)**:
   - Verifies verbatim `case_id`, all `output_contract` fields, and honest `status`/`uncertainty`.
   - Rejects masked execution failures (`status="completed"` when `exit_code != 0` or `timed_out=true`), post-run script tampering, determinism failure, and `NaN`/`Inf` in any output JSON/CSV.
   - Validates rendered PNG/PDF previews by binary signature (`\x89PNG` IHDR width/height, `%PDF-`/`%%EOF`).
   - Builds an authoritative number pool strictly from executed non-tampered artifacts and raw input profiles (never letting `result.json` ground itself), then checks every numeric metric in `result.json` and `report.md` with precision-aware tolerance and named-key conflict detection.

## 5. Known Limitations & Honest Boundaries

- **Parquet profiling**: Requires `pyarrow` for full schema/row extraction; without it, Script 1 performs magic-byte validation and reports `metadata_only_requires_pyarrow_or_pandas`.
- **PDF parsing**: Relies on an installed backend (`pymupdf` -> `pdfplumber` -> `pypdf` -> `pdftotext`); if none exists, Script 1 reports `[PDF_TEXT_EXTRACTION_UNAVAILABLE]` cleanly without guessing.
- **Semantic domain judgment**: Automated static/grounding scripts detect exact duplicate rows, missing sentinels, non-finite values, and ungrounded metrics, but domain decisions (such as whether exact duplicates represent legitimate experimental replicates or ETL duplicates) require consulting the data dictionary and documenting the choice (or running a sensitivity analysis).
- **Non-Python scripts**: `repro_exec_runner.py` currently performs AST auditing specifically for Python scripts; R or shell workflows can be inspected in Stage 1 and invoked from a thin deterministic Python driver if needed.

## 6. Reuse & Extension Guide

- Copy `resources/analysis_script_template.py` as a clean baseline for any tabular/SQLite scientific analysis.
- Reuse `resources/sci_code_rubric.json` as an automated checklist in CI pipelines or peer code reviews.
- All scripts accept explicit path arguments (`--input-dir`, `--out-dir`, `--watch-dir`, `--manifest`, `--result-json`), enabling direct reuse across Linux, macOS, and Windows workspaces outside Harbor.
