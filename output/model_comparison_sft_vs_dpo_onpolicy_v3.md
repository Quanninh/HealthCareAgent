# Post-SFT QLoRA DPO Evaluation Report (8B Base → SFT → SFT + DPO)

*Generated: 2026-12-28 10:31:40 UTC*

> **Evaluation Parity:** All three models share `meta-llama/Llama-3.1-8B-Instruct`, held-out benchmark `dataset/test_benchmark.jsonl` (**N = 315**, 198 POSITIVE / 117 NEGATIVE), prompt mode (`--no_candidate_hint`), decoding (`temperature=0.0`, `max_new_tokens=512`), and 8B Base / SFT baseline from Job `3710` (2026-12-18 15:27:36 UTC).

## Executive Summary & DPO Acceptance Checklist

- **Current Best Overall:** **SFT (Baseline 8B)** — Macro-F1 **86.40%** (-0.64% vs. SFT, +5.04% vs. Base), Balanced Accuracy **86.40%** (-0.51% vs. SFT, +3.42% vs. Base).
- **Acceptance Checks Passed:** **2 / 6**
  - [ ] **NEGATIVE Specificity > SFT (82.91%):** 82.91% (+0.00%)
  - [ ] **POSITIVE Sensitivity >= 90.00%:** 89.90% (-1.01% vs. SFT)
  - [ ] **Balanced Accuracy > SFT (86.91%):** 86.40% (-0.51%)
  - [ ] **Binary Macro-F1 > SFT (87.04%):** 86.40% (-0.64%)
  - [x] **Presentation Grounding > SFT (0.4129):** 0.4199 (+0.0070)
  - [x] **3-Part Format Compliance = 100.00%:** 100.00%

## 1. DPO Training & Validation Diagnostics

| Field | Value |
| :--- | :--- |
| **DPO Training Job** | Job `4717` |
| **SFT Starting Adapter** | `/home/koikk/HealthCareAgent/checkpoints/final_adapter` (96.5 MB) |
| **DPO Output Adapter** | `/home/koikk/HealthCareAgent/checkpoints/dpo_onpolicy_v3_8b_sft/final_dpo_adapter` (176.5 MB) |
| **Train / Val Preference Pairs** | 1007 / 115 |
| **Candidate Hint** | `False` |
| **DPO Config** | `beta=0.2, rpo_alpha=0.1, lr=5e-06, epochs=1.0` |
| **Batch / Lengths** | `bs=2, grad_accum=8, max_prompt=1536, max_len=2048` |
| **Trainable / Total Params** | 41,943,040 / 8,114,147,328 (0.5169%) |
| **Training Runtime** | 23m 41s (1,421s) |
| **Avg / Final Train Loss** | 0.6041 / 0.5204 |
| **Final Train `rewards/margins`** | 0.6055 |
| **Final Train `rewards/accuracies`** | 98.75% |
| **Best Val `eval_loss`** | 0.5307 |
| **Best Val `eval_rewards/margins`** | 0.5869 |
| **Best Val `eval_rewards/accuracies`** | 98.28% |

### Validation Progression (`dataset/val_dpo.jsonl`)

| Epoch | `eval_loss` | `eval_rewards/margins` | `eval_rewards/accuracies` | `eval_logps/chosen` | `eval_logps/rejected` |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0.318 | 0.6235 | 0.3320 | 96.55% | -148.00 | -102.10 |
| 0.635 | 0.5420 | 0.5549 | 99.14% | -148.30 | -103.50 |
| 0.952 | 0.5307 ⭐ *(best)* | 0.5869 | 98.28% | -148.30 | -103.70 |
| 1.000 | 0.5351 | 0.5765 | 98.28% | -148.40 | -103.70 |

## 2. Held-Out Benchmark Comparison (8B Base → SFT → SFT + DPO)

### Track 1 — Label-Aware Diagnostic Adjudication

| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **Balanced Accuracy** | 82.98% | 86.91% | 86.40% | -0.51% | +3.42% |
| **Macro-F1** | 81.36% | 87.04% | 86.40% | -0.64% | +5.04% |
| **Overall Label Accuracy** | 81.90% | 87.94% | 87.30% | -0.64% | +5.40% |
| **POSITIVE Sensitivity / Recall** | 78.79% | 90.91% | 89.90% | -1.01% | +11.11% |
| **NEGATIVE Specificity (Rule-Out)** | 87.18% | 82.91% | 82.91% | +0.00% | -4.27% |
| **POSITIVE F1** | 84.55% | 90.45% | 89.90% | -0.55% | +5.35% |
| **NEGATIVE F1** | 78.16% | 83.62% | 82.91% | -0.71% | +4.75% |
| **Clinical Success Rate** | 81.90% | 87.94% | 87.30% | -0.64% | +5.40% |

### Confusion Matrix (3 Models)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Bal. Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 8B Base | 156 | 42 | 102 | 15 | 78.79% | 87.18% | 91.23% | 70.83% | 82.98% | 81.36% |
| SFT (Baseline 8B) | 180 | 18 | 97 | 20 | 90.91% | 82.91% | 90.00% | 84.35% | 86.91% | 87.04% |
| SFT + DPO | 178 | 20 | 97 | 20 | 89.90% | 82.91% | 89.90% | 82.91% | 86.40% | 86.40% |

### Case-Level Transitions

| Outcome | SFT vs. 8B Base | SFT + DPO vs. 8B Base | SFT + DPO vs. SFT |
| :--- | ---: | ---: | ---: |
| **Clinical Wins (Ref ✗ → New ✓)** | 38 | 37 | 1 |
| **Retained (Ref ✓ → New ✓)** | 239 | 238 | 274 |
| **Regressions (Ref ✓ → New ✗)** | 19 (15 FP / 4 FN) | 20 (16 FP / 4 FN) | 3 (1 FP / 2 FN) |
| **Both Erred (Ref ✗ → New ✗)** | 19 | 20 | 37 |
| **Net Clinical Gain (Wins − Reg.)** | +19 (+6.03%) | +17 (+5.40%) | -2 (-0.63%) |

### Track 2 — Semantic Similarity & Open-Diagnosis Metrics

| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **BERTScore Recall (Primary)** | 0.8302 | 0.8579 | 0.8597 | +0.0018 | +0.0295 |
| **BERTScore F1** | 0.8262 | 0.8649 | 0.8644 | -0.0005 | +0.0382 |
| **BERTScore Precision** | 0.8227 | 0.8726 | 0.8698 | -0.0028 | +0.0471 |
| **Presentation Grounding** | 0.5246 | 0.4129 | 0.4199 | +0.0070 | -0.1047 |
| **Open-Diagnosis Precision** | 0.7466 | 0.8325 | 0.8265 | -0.0060 | +0.0799 |
| **Open-Diagnosis Recall** | 0.8032 | 0.8794 | 0.8730 | -0.0064 | +0.0698 |
| **Open-Diagnosis F1** | 0.7639 | 0.8473 | 0.8413 | -0.0060 | +0.0774 |
| **Open-Diagnosis Exact Match** | 69.84% | 79.05% | 78.41% | -0.64% | +8.57% |
| **Avg Hallucinations / Case** | 0.22 | 0.22 | 0.21 | -0.01 | -0.01 |
| **BERTScore Backend** | `roberta-large` | `roberta-large` | `roberta-large` | — | — |

### Track 3 — Protocol Adherence & Lexical Overlap (ROUGE)

| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **3-Part Structure Compliance** | 99.68% | 100.00% | 100.00% | +0.00% | +0.32% |
| **Target Disease Header Match** | 42.22% | 73.97% | 74.92% | +0.95% | +32.70% |
| **Etiologic Subtype Mention** | 90.48% | 96.83% | 98.41% | +1.58% | +7.93% |
| **Joint 3-Part + Label Success** | 81.59% | 87.94% | 87.30% | -0.64% | +5.71% |
| **ROUGE-L Recall** | 0.1932 | 0.2406 | 0.2431 | +0.0025 | +0.0499 |
| **ROUGE-L F1** | 0.1114 | 0.2569 | 0.2540 | -0.0029 | +0.1426 |
| **ROUGE-1 F1** | 0.1847 | 0.3442 | 0.3431 | -0.0011 | +0.1584 |
| **ROUGE-2 F1** | 0.0379 | 0.1309 | 0.1279 | -0.0030 | +0.0900 |

## 3. Per-Disease Breakdown Across All 17 Diseases

*Cells for SFT and SFT + DPO show `Label Acc (Sensitivity / Specificity)`.*

| Disease | N (P/N) | 8B Base Acc | SFT (Baseline 8B) | SFT + DPO | Δ Acc (DPO vs. SFT) |
| :--- | :---: | ---: | :---: | :---: | ---: |
| Aspergillosis | 22 (13/9) | 100.00% | 100.00% (100.00% / 100.00%) | 95.45% (100.00% / 88.89%) | -4.55% |
| Brucellosis | 24 (14/10) | 75.00% | 83.33% (85.71% / 80.00%) | 83.33% (85.71% / 80.00%) | +0.00% |
| COVID-19 | 20 (13/7) | 65.00% | 70.00% (84.62% / 42.86%) | 70.00% (84.62% / 42.86%) | +0.00% |
| Cryptococcosis | 20 (14/6) | 90.00% | 100.00% (100.00% / 100.00%) | 100.00% (100.00% / 100.00%) | +0.00% |
| Cytomegalovirus | 21 (11/10) | 85.71% | 95.24% (100.00% / 90.00%) | 95.24% (100.00% / 90.00%) | +0.00% |
| Dengue | 20 (12/8) | 45.00% | 75.00% (75.00% / 75.00%) | 75.00% (75.00% / 75.00%) | +0.00% |
| Echinococcosis | 22 (14/8) | 90.91% | 95.45% (100.00% / 87.50%) | 95.45% (100.00% / 87.50%) | +0.00% |
| HIV_AIDS | 13 (7/6) | 76.92% | 69.23% (57.14% / 83.33%) | 69.23% (57.14% / 83.33%) | +0.00% |
| Histoplasmosis | 14 (9/5) | 92.86% | 92.86% (100.00% / 80.00%) | 92.86% (100.00% / 80.00%) | +0.00% |
| Leishmaniasis | 24 (14/10) | 100.00% | 95.83% (100.00% / 90.00%) | 95.83% (100.00% / 90.00%) | +0.00% |
| Leprosy | 8 (5/3) | 75.00% | 87.50% (100.00% / 66.67%) | 75.00% (80.00% / 66.67%) | -12.50% |
| Malaria | 20 (13/7) | 80.00% | 70.00% (84.62% / 42.86%) | 70.00% (84.62% / 42.86%) | +0.00% |
| Neurocysticercosis | 9 (6/3) | 88.89% | 88.89% (100.00% / 66.67%) | 100.00% (100.00% / 100.00%) | +11.11% |
| Nocardiosis | 10 (7/3) | 90.00% | 80.00% (85.71% / 66.67%) | 80.00% (85.71% / 66.67%) | +0.00% |
| Pneumocystis | 20 (12/8) | 95.00% | 100.00% (100.00% / 100.00%) | 100.00% (100.00% / 100.00%) | +0.00% |
| Syphilis | 21 (14/7) | 71.43% | 100.00% (100.00% / 100.00%) | 95.24% (92.86% / 100.00%) | -4.76% |
| Tuberculosis | 27 (20/7) | 74.07% | 81.48% (75.00% / 100.00%) | 81.48% (75.00% / 100.00%) | +0.00% |

*Disease-level accuracy vs. SFT across 17 diseases — Improved: 1, Tied: 13, Regressed: 3.*

## 4. Key Takeaways & Recommendation

1. **Direct DPO Impact vs. SFT:** Net clinical gain of **-2 (-0.63%)** cases (1 wins / 3 (1 FP / 2 FN) regressions) directly relative to SFT, shifting Sensitivity -1.01% and Specificity +0.00%.
2. **Overall Lift vs. 8B Base:** SFT + DPO achieved **+17 (+5.40%)** net gain vs. 8B Base (compared to **+19 (+6.03%)** for SFT alone).
3. **Semantic Grounding & Format:** Presentation Grounding changed by **+0.0070** (0.4129 → 0.4199), BERTScore F1 changed by **-0.0005**, and 3-Part Structure Compliance is **100.00%**.
4. **Recommendation:** Keep **`SFT (Baseline 8B)`** (`checkpoints/final_adapter`) as the active checkpoint for now. Inspect `rewards/margins`, `logps/chosen`, and the per-disease regressions below to tune `beta`, `learning_rate`, or `rpo_alpha` (or explore GRPO with explicit FP penalties).
