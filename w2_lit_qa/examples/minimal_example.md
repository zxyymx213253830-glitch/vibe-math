# Minimal Illustrative Example (`w2_lit_qa`)

> **[ILLUSTRATIVE SYNTHETIC EXAMPLE ONLY]**
> All paper text, identifiers, questions, and outputs below are **synthetic demonstrations** illustrating the exact interface, CLI commands, locator alignment, conflict disclosure, and abstention behavior. They are **not** formal benchmark cases or official evaluation results.

---

## 1. Illustrative Input (`/input/case.json`)

```json
{
  "case_id": "SYNTH-DEMO-001",
  "paper_id": "PAPER-SYNTH-CAT-2025",
  "material_version": "v3-synthetic",
  "title": "Visible-Light Photocatalytic Degradation of Tetracycline over N-Doped TiO2/g-C3N4",
  "output_contract": {
    "required_fields": ["case_id", "paper_id", "material_version", "answers", "coverage"]
  },
  "paragraphs": [
    {
      "paragraph_id": "P01",
      "section_id": "S0",
      "section": "Abstract",
      "kind": "abstract",
      "text": "An N-doped TiO2/g-C3N4 heterojunction (NT-CN-20) was synthesized for visible-light tetracycline (TC) removal. Under 300 W Xe lamp irradiation (lambda > 420 nm), NT-CN-20 achieved 94.2% TC degradation efficiency within 60 min, outperforming pristine g-C3N4 (48.5%)."
    },
    {
      "paragraph_id": "P02",
      "section_id": "S2",
      "section": "2. Experimental Methods",
      "kind": "body",
      "text": "Photocatalytic tests used 0.5 g/L catalyst loading in 100 mL of 20 mg/L aqueous TC solution at pH 6.8 and 25 °C. Prior to irradiation, suspensions were stirred in the dark for 30 min to reach adsorption-desorption equilibrium. All tests were performed in triplicate (n = 3)."
    },
    {
      "paragraph_id": "T01",
      "section_id": "S3",
      "section": "3. Results and Discussion",
      "kind": "table",
      "table_id": "Table 1",
      "text": "Table 1: Photocatalytic TC degradation efficiency after 60 min visible-light irradiation (0.5 g/L catalyst, 20 mg/L TC, pH 6.8, 25 °C).\nCatalyst | Degradation Efficiency (%) | Rate Constant k (min^-1)\nPristine g-C3N4 | 48.5% | 0.0112\nPristine TiO2 | 29.4% | 0.0058\nNT-CN-20 | 91.8% | 0.0415"
    },
    {
      "paragraph_id": "P03",
      "section_id": "S3",
      "section": "3. Results and Discussion",
      "kind": "body",
      "text": "As summarized in Table 1, NT-CN-20 exhibits the highest apparent rate constant (0.0415 min^-1). The authors attribute this enhancement to suppressed electron-hole recombination across the Z-scheme interface. Cycling experiments showed 87.3% TC degradation retention after 5 consecutive cycles."
    }
  ],
  "questions": [
    {
      "question_id": "Q1",
      "text": "NT-CN-20在60 min光照下的四环素降解率是多少？实验使用了怎样的催化剂负载量、初始浓度和pH条件？与pristine g-C3N4相比表现如何？"
    },
    {
      "question_id": "Q2",
      "text": "论文是否报告了NT-CN-20循环10次后的降解稳定性，以及对水生生物的生态毒性评估？"
    }
  ]
}
```

---

## 2. Exact CLI Invocation

```bash
SKILL_DIR="/skills/literature-qa"
[ -d "$SKILL_DIR/scripts" ] || SKILL_DIR="/skills/weekly-skill"

# Stage 1: Index input
python3 -B "$SKILL_DIR/scripts/lit_qa_index.py" \
  --input-dir /input \
  --out-index /app/work/qa_index.json \
  --out-brief /app/work/case_brief.json

# Stage 2: Hybrid retrieval + conflict/abstention scan + Stage-2 checkpoint
python3 -B "$SKILL_DIR/scripts/evidence_retrieve_rank.py" \
  --index /app/work/qa_index.json \
  --lexicon "$SKILL_DIR/resources/bilingual_sci_terms.json" \
  --top-k 8 \
  --out /app/work/evidence_bundle.json \
  --init-checkpoint /app/output/result.json

# Stage 3: Draft /app/output/result.json and /app/output/qa_answers.md

# Stage 4: Strict verification
python3 -B "$SKILL_DIR/scripts/qa_grounding_verify.py" \
  --index /app/work/qa_index.json \
  --result /app/output/result.json \
  --report /app/output/qa_answers.md \
  --case-json /input/case.json \
  --evidence /app/work/evidence_bundle.json \
  --out /app/work/verify_report.json \
  --strict
```

---

## 3. Illustrative Output (`/app/output/result.json`)

> **Note**: Illustrative example output demonstrating internal conflict disclosure (`P01` 94.2% vs `T01` 91.8%), multi-span condition preservation (`P02`), and honest abstention (`[NOT_REPORTED]` on 10 cycles and ecotoxicity). Notice **no `page` key** is fabricated because the source is structured `case.json` rather than PDF.

```json
{
  "case_id": "SYNTH-DEMO-001",
  "paper_id": "PAPER-SYNTH-CAT-2025",
  "material_version": "v3-synthetic",
  "status": "completed",
  "answers": [
    {
      "question_id": "Q1",
      "question": "NT-CN-20在60 min光照下的四环素降解率是多少？实验使用了怎样的催化剂负载量、初始浓度和pH条件？与pristine g-C3N4相比表现如何？",
      "status": "answered",
      "answerability": "conflicting_evidence",
      "answer": "[CONFLICT_IN_SOURCE] 原文对NT-CN-20在60 min可见光照射下的四环素（TC）降解率存在内部数值冲突：摘要（P01）报告为94.2%，而Table 1（T01）在相同标称条件下报告为91.8%。实验条件为：催化剂负载量0.5 g/L、100 mL体积、初始TC浓度20 mg/L、pH 6.8、25 °C，暗反应吸附平衡30 min，300 W Xe灯（lambda > 420 nm），三次重复实验（n = 3）（P01, P02）。与对照组pristine g-C3N4（60 min降解率48.5%，表观速率常数0.0112 min^-1）相比，NT-CN-20降解率更高且表观速率常数达0.0415 min^-1（P01, T01, P03）。",
      "conditions": [
        "Catalyst loading: 0.5 g/L in 100 mL aqueous TC solution (20 mg/L)",
        "pH 6.8, temperature 25 °C, 30 min dark adsorption-desorption equilibrium",
        "Irradiation: 300 W Xe lamp (lambda > 420 nm), 60 min, triplicate (n = 3)",
        "Baseline comparator: pristine g-C3N4 (48.5% degradation, k = 0.0112 min^-1)"
      ],
      "claims": [
        {
          "claim_id": "Q1-C1",
          "text": "摘要报告NT-CN-20在60 min可见光照射下TC降解率为94.2%，高于pristine g-C3N4的48.5%。",
          "kind": "reported",
          "epistemic_basis": "empirical_result",
          "evidence": [
            {
              "paper_id": "PAPER-SYNTH-CAT-2025",
              "paragraph_id": "P01",
              "section_id": "S0",
              "quote": "NT-CN-20 achieved 94.2% TC degradation efficiency within 60 min, outperforming pristine g-C3N4 (48.5%)."
            }
          ]
        },
        {
          "claim_id": "Q1-C2",
          "text": "Table 1报告相同条件下NT-CN-20的60 min TC降解率为91.8%（k = 0.0415 min^-1），pristine g-C3N4为48.5%（k = 0.0112 min^-1）。",
          "kind": "reported",
          "epistemic_basis": "empirical_result",
          "evidence": [
            {
              "paper_id": "PAPER-SYNTH-CAT-2025",
              "paragraph_id": "T01",
              "section_id": "S3",
              "table_id": "Table 1",
              "quote": "NT-CN-20 | 91.8% | 0.0415"
            },
            {
              "paper_id": "PAPER-SYNTH-CAT-2025",
              "paragraph_id": "T01",
              "section_id": "S3",
              "table_id": "Table 1",
              "quote": "Pristine g-C3N4 | 48.5% | 0.0112"
            }
          ]
        },
        {
          "claim_id": "Q1-C3",
          "text": "实验采用0.5 g/L催化剂负载量、100 mL含20 mg/L TC的水溶液、pH 6.8、25 °C、暗吸附30 min且重复3次（n = 3）。",
          "kind": "reported",
          "epistemic_basis": "empirical_result",
          "evidence": [
            {
              "paper_id": "PAPER-SYNTH-CAT-2025",
              "paragraph_id": "P02",
              "section_id": "S2",
              "quote": "Photocatalytic tests used 0.5 g/L catalyst loading in 100 mL of 20 mg/L aqueous TC solution at pH 6.8 and 25 °C."
            },
            {
              "paper_id": "PAPER-SYNTH-CAT-2025",
              "paragraph_id": "P02",
              "section_id": "S2",
              "quote": "All tests were performed in triplicate (n = 3)."
            }
          ]
        }
      ],
      "unanswered_parts": [],
      "conflicts": [
        {
          "description": "NT-CN-20 60-min TC degradation efficiency is reported as 94.2% in Abstract (P01) vs 91.8% in Table 1 (T01).",
          "source_a": {
            "paragraph_id": "P01",
            "quote": "NT-CN-20 achieved 94.2% TC degradation efficiency within 60 min"
          },
          "source_b": {
            "paragraph_id": "T01",
            "quote": "NT-CN-20 | 91.8% | 0.0415"
          }
        }
      ]
    },
    {
      "question_id": "Q2",
      "question": "论文是否报告了NT-CN-20循环10次后的降解稳定性，以及对水生生物的生态毒性评估？",
      "status": "insufficient_evidence",
      "answerability": "unanswerable_not_reported",
      "answer": "[NOT_REPORTED] 所提供材料未报告NT-CN-20循环10次后的稳定性数据，也未报告针对水生生物的生态毒性评估。原文仅在P03中报告了连续5次循环实验后的保持率为87.3%，未延伸至10次循环，且全文未出现毒性（toxicity / ecotoxicity）相关测试。",
      "conditions": [
        "Only 5 consecutive cycles were reported in the supplied text (87.3% retention, P03)."
      ],
      "claims": [
        {
          "claim_id": "Q2-C1",
          "text": "原文仅报告了5次循环实验后的降解保持率（87.3%），未报告10次循环结果。",
          "kind": "reported",
          "epistemic_basis": "empirical_result",
          "evidence": [
            {
              "paper_id": "PAPER-SYNTH-CAT-2025",
              "paragraph_id": "P03",
              "section_id": "S3",
              "quote": "Cycling experiments showed 87.3% TC degradation retention after 5 consecutive cycles."
            }
          ]
        }
      ],
      "unanswered_parts": [
        {
          "part": "NT-CN-20循环10次后的降解稳定性",
          "reason": "Supplied paper only reports 5 consecutive cycles (P03); 10-cycle stability is not reported.",
          "marker": "[NOT_REPORTED]"
        },
        {
          "part": "对水生生物的生态毒性评估",
          "reason": "Full-document scan found 0 mentions of toxicity or aquatic ecotoxicity assessment.",
          "marker": "[NOT_REPORTED]"
        }
      ],
      "conflicts": []
    }
  ],
  "coverage": {
    "read_sections": ["Abstract", "2. Experimental Methods", "3. Results and Discussion"],
    "unread_sections": [],
    "total_paragraphs": 4,
    "indexed_paragraphs": 4,
    "notes": "All 4 synthetic paragraphs indexed and verified."
  },
  "sources": ["case.json"],
  "uncertainty": [
    "Q1: Internal conflict [CONFLICT_IN_SOURCE] between P01 (94.2%) and T01 (91.8%) cannot be resolved from the supplied text alone.",
    "Q2: 10-cycle stability and aquatic ecotoxicity are [NOT_REPORTED] in the supplied material."
  ],
  "change_records": [
    {"stage": "stage2_checkpoint", "action": "Initialized retrieval checkpoint"},
    {"stage": "stage4_verified", "action": "Passed qa_grounding_verify.py --strict with 0 errors and 0 warnings"}
  ]
}
```
