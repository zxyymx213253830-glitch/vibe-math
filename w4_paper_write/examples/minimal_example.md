# Minimal Illustrative End-to-End Example

> **DISCLAIMER (Illustrative Example Only)**: All inputs, numbers, citations, and outputs below are **synthetic illustrative data** created solely to demonstrate the Skill's CLI interfaces, evidence traceability workflow, and verification outputs. They are **NOT** official benchmark cases or pre-baked test answers.

---

## 1. Illustrative `/input/` Workspace

Suppose `/input/` contains five files:

1. `/input/case.json`:
   ```json
   {
     "case_id": "demo-imrad-001",
     "language": "en",
     "venue": "Journal of Computational Sensing",
     "citation_style": "APA",
     "word_limit": 2000,
     "output_contract": {
       "required_fields": ["case_id", "status", "manuscript_path", "evidence_ledger_path", "sources", "uncertainty", "change_records"]
     }
   }
   ```
2. `/input/task.md`:
   > Draft a complete IMRaD short paper in English (APA citation style) from the experimental table, config, notes, and BibTeX file. Keep all numbers grounded and explicitly tag any missing metadata.
3. `/input/results.csv`:
   ```csv
   Method,Accuracy (%),Macro-F1 (%),Latency (ms),p-value vs Baseline
   Baseline-CNN,87.8 ± 0.5,85.2 ± 0.6,24.6,—
   Adaptive-Net,91.2 ± 0.4,89.5 ± 0.5,19.4,0.002
   ```
4. `/input/config.yaml`:
   ```yaml
   dataset: SensorBench-Mini
   sample_size: 480
   learning_rate: 0.0001
   batch_size: 32
   epochs: 50
   ```
5. `/input/refs.bib`:
   ```bibtex
   @article{chen2022sensor,
     author = {Chen, Lin and Patel, Raj},
     title = {Low-Latency Spectral Filtering for Acoustic Arrays},
     journal = {IEEE Transactions on Sensing},
     year = {2022},
     volume = {18},
     pages = {112--124},
     doi = {10.1109/TSENS.2022.100042}
   }
   ```

Notice two realistic imperfections in `/input/`:
- `config.yaml` does **not** specify a random seed (`[MISSING_IN_SOURCE:random_seed]`).
- No ethics or data availability statement is provided (`[MISSING_IN_SOURCE:data_availability]`).

---

## 2. Step-by-Step CLI Invocation

### Step A — Materials Intake
```bash
python3 /skills/weekly-skill/scripts/manuscript_materials_intake.py \
  --input-dir /input \
  --work-dir /app/work
```
Illustrative stdout:
```text
[INTAKE OK] case_id=demo-imrad-001 lang=en style=APA files=5 tables=1 deltas=6 bib=1 conflicts=0 missing=0
```
Script 1 automatically computes the exact baseline deltas from `results.csv`:
- Accuracy: `91.2 - 87.8 = +3.4 pp` (`+3.87%` relative)
- Macro-F1: `89.5 - 85.2 = +4.3 pp`
- Latency: `19.4 - 24.6 = -5.2 ms` (`-21.14%` relative)

### Step B — Stage-2 Early Checkpoint
```bash
python3 /skills/weekly-skill/scripts/imrad_coherence_audit.py \
  --materials-index /app/work/materials_index.json \
  --case-brief /app/work/case_brief.json \
  --init-checkpoint /app/output/result.json \
  --output /app/work/imrad_audit.json
```
Writes an honest `status: "partial"` `/app/output/result.json` with `case_id: "demo-imrad-001"` and all required `output_contract` fields initialized.

### Step C — Grounded Manuscript & Evidence Ledger (Illustrative Excerpt)

Illustrative `/app/output/manuscript.md` excerpt:
```markdown
# Adaptive-Net for Low-Latency Acoustic Classification on SensorBench-Mini

## Abstract
Acoustic array sensing requires accurate classification under tight latency constraints. We evaluate Adaptive-Net against Baseline-CNN on SensorBench-Mini (n = 480). Adaptive-Net achieves 91.2 ± 0.4% accuracy (+3.4 pp over Baseline-CNN at 87.8 ± 0.5%, p = 0.002), 89.5 ± 0.5% Macro-F1 (+4.3 pp), and 19.4 ms latency (-5.2 ms). Results are limited to a single benchmark without multi-seed variance reporting ([MISSING_IN_SOURCE:random_seed]).

## 1. Introduction
Spectral filtering pipelines have reduced array latency in prior studies (Chen & Patel, 2022), yet accuracy-latency trade-offs remain challenging on compact benchmarks [NEEDS_CITATION]. Our contributions are:
- **Contribution 1**: Evaluate Adaptive-Net on SensorBench-Mini using reproducible training hyperparameters.
- **Contribution 2**: Quantify accuracy, Macro-F1, and latency improvements of Adaptive-Net over Baseline-CNN.

## 2. Methods
Experiments use SensorBench-Mini (n = 480). Adaptive-Net and Baseline-CNN are trained with learning rate 0.0001, batch size 32, and 50 epochs (random seed: [MISSING_IN_SOURCE:random_seed]). We compare Accuracy (%), Macro-F1 (%), and Latency (ms).

## 3. Results
As summarized in Table 1, Adaptive-Net attains 91.2 ± 0.4% accuracy (+3.4 pp, p = 0.002), 89.5 ± 0.5% Macro-F1 (+4.3 pp), and 19.4 ms latency (-5.2 ms vs. 24.6 ms for Baseline-CNN).

**Table 1.** Quantitative comparison on SensorBench-Mini (n = 480).

| Method | Accuracy (%) | Macro-F1 (%) | Latency (ms) | p-value vs Baseline |
|---|---:|---:|---:|---:|
| Baseline-CNN | 87.8 ± 0.5 | 85.2 ± 0.6 | 24.6 | — |
| Adaptive-Net | 91.2 ± 0.4 | 89.5 ± 0.5 | 19.4 | 0.002 |

## 4. Discussion
Consistent with spectral efficiency observations by Chen & Patel (2022), Adaptive-Net lowers inference latency by 5.2 ms while raising Macro-F1 by 4.3 pp.

### 4.1 Limitations
- Evaluation is restricted to SensorBench-Mini (n = 480); cross-domain generalization is untested.
- Random seed and data availability details were absent in source files ([MISSING_IN_SOURCE:random_seed], [MISSING_IN_SOURCE:data_availability]).

## 5. Conclusion
On SensorBench-Mini (n = 480), Adaptive-Net improves accuracy to 91.2 ± 0.4% (+3.4 pp, p = 0.002) and reduces latency to 19.4 ms compared with Baseline-CNN.

## 6. Declarations
- **Data Availability**: [MISSING_IN_SOURCE:data_availability]

## References
Chen, L., & Patel, R. (2022). Low-Latency Spectral Filtering for Acoustic Arrays. *IEEE Transactions on Sensing*, 18, 112-124. https://doi.org/10.1109/TSENS.2022.100042
```

Illustrative `/app/output/evidence_ledger.json` excerpt:
```json
{
  "case_id": "demo-imrad-001",
  "claims": [
    {
      "claim_id": "C001",
      "section": "Abstract, Results (Table 1), Conclusion",
      "claim_text": "Adaptive-Net achieves 91.2 ± 0.4% accuracy (+3.4 pp vs Baseline-CNN 87.8 ± 0.5%, p = 0.002).",
      "source_locators": ["results.csv:row3", "results.csv:row2", "results.csv:row3-vs-row2"],
      "evidence_type": "data",
      "verification_status": "verified"
    },
    {
      "claim_id": "C002",
      "section": "Methods",
      "claim_text": "SensorBench-Mini n = 480, lr = 0.0001, batch_size = 32, epochs = 50.",
      "source_locators": ["config.yaml:L1", "config.yaml:L2", "config.yaml:L3", "config.yaml:L4", "config.yaml:L5"],
      "evidence_type": "config",
      "verification_status": "verified"
    },
    {
      "claim_id": "C003",
      "section": "Introduction, Discussion",
      "claim_text": "Spectral filtering efficiency in Chen & Patel (2022).",
      "source_locators": ["refs.bib:L1-L9"],
      "evidence_type": "literature",
      "verification_status": "verified"
    }
  ]
}
```

### Step D — Coherence Audit & Strict Verification
```bash
python3 /skills/weekly-skill/scripts/imrad_coherence_audit.py \
  --manuscript /app/output/manuscript.md \
  --materials-index /app/work/materials_index.json \
  --case-brief /app/work/case_brief.json \
  --rubric /skills/weekly-skill/resources/imrad_writing_rubric.json \
  --output /app/work/imrad_audit.json \
  --strict

python3 /skills/weekly-skill/scripts/manuscript_grounding_verify.py \
  --manuscript /app/output/manuscript.md \
  --materials-index /app/work/materials_index.json \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --evidence-ledger /app/output/evidence_ledger.json \
  --imrad-audit /app/work/imrad_audit.json \
  --output /app/work/verification_report.json \
  --strict
```
Illustrative stdout:
```text
[IMRAD AUDIT PASS] errors=0 warnings=0 report=/app/work/imrad_audit.json
[GROUNDING VERIFY PASS] errors=0 warnings=0 nums=21/21 cites=2 refs=1 ledger=3
```
