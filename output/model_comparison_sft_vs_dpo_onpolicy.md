# Post-SFT QLoRA DPO Evaluation Report (8B Base → SFT → SFT + DPO)

*Generated: 2026-12-27 16:16:47 UTC*

> **Evaluation Parity:** All three models share `meta-llama/Llama-3.1-8B-Instruct`, held-out benchmark `dataset/test_benchmark.jsonl` (**N = 315**, 198 POSITIVE / 117 NEGATIVE), prompt mode (`--no_candidate_hint`), decoding (`temperature=0.0`, `max_new_tokens=512`), and 8B Base / SFT baseline from Job `3710` (2026-12-18 15:27:36 UTC).

## Executive Summary & DPO Acceptance Checklist

- **Current Best Overall:** **SFT (Baseline 8B)** — Macro-F1 **83.37%** (-3.67% vs. SFT, +2.01% vs. Base), Balanced Accuracy **82.81%** (-4.10% vs. SFT, -0.17% vs. Base).
- **Acceptance Checks Passed:** **3 / 6**
  - [ ] **NEGATIVE Specificity > SFT (82.91%):** 75.21% (-7.70%)
  - [x] **POSITIVE Sensitivity >= 90.00%:** 90.40% (-0.51% vs. SFT)
  - [ ] **Balanced Accuracy > SFT (86.91%):** 82.81% (-4.10%)
  - [ ] **Binary Macro-F1 > SFT (87.04%):** 83.37% (-3.67%)
  - [x] **Presentation Grounding > SFT (0.4129):** 0.4619 (+0.0490)
  - [x] **3-Part Format Compliance = 100.00%:** 100.00%

## 1. DPO Training & Validation Diagnostics

| Field | Value |
| :--- | :--- |
| **DPO Training Job** | Job `4588` |
| **SFT Starting Adapter** | `/home/koikk/HealthCareAgent/checkpoints/final_adapter` (96.5 MB) |
| **DPO Output Adapter** | `/home/koikk/HealthCareAgent/checkpoints/dpo_onpolicy_8b_sft/final_dpo_adapter` (176.5 MB) |
| **Train / Val Preference Pairs** | 1405 / 153 |
| **Candidate Hint** | `False` |
| **DPO Config** | `beta=0.1, rpo_alpha=0.5, lr=2e-05, epochs=1.0` |
| **Batch / Lengths** | `bs=2, grad_accum=8, max_prompt=1536, max_len=2048` |
| **Trainable / Total Params** | 41,943,040 / 8,114,147,328 (0.5169%) |
| **Training Runtime** | 33m 3s (1,983s) |
| **Avg / Final Train Loss** | 0.6611 / 0.5706 |
| **Final Train `rewards/margins`** | 2.4360 |
| **Final Train `rewards/accuracies`** | 99.38% |
| **Best Val `eval_loss`** | 0.5901 |
| **Best Val `eval_rewards/margins`** | 2.3030 |
| **Best Val `eval_rewards/accuracies`** | 99.35% |

### Validation Progression (`dataset/val_dpo.jsonl`)

| Epoch | `eval_loss` | `eval_rewards/margins` | `eval_rewards/accuracies` | `eval_logps/chosen` | `eval_logps/rejected` |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0.284 | 0.6561 | 1.6960 | 99.35% | -157.60 | -126.80 |
| 0.569 | 0.5981 | 2.2450 | 99.35% | -160.80 | -135.50 |
| 0.854 | 0.5913 | 2.2970 | 99.35% | -160.30 | -135.60 |
| 1.000 | 0.5901 ⭐ *(best)* | 2.3030 | 99.35% | -160.20 | -135.60 |

## 2. Held-Out Benchmark Comparison (8B Base → SFT → SFT + DPO)

### Track 1 — Label-Aware Diagnostic Adjudication

| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **Balanced Accuracy** | 82.98% | 86.91% | 82.81% | -4.10% | -0.17% |
| **Macro-F1** | 81.36% | 87.04% | 83.37% | -3.67% | +2.01% |
| **Overall Label Accuracy** | 81.90% | 87.94% | 84.76% | -3.18% | +2.86% |
| **POSITIVE Sensitivity / Recall** | 78.79% | 90.91% | 90.40% | -0.51% | +11.61% |
| **NEGATIVE Specificity (Rule-Out)** | 87.18% | 82.91% | 75.21% | -7.70% | -11.97% |
| **POSITIVE F1** | 84.55% | 90.45% | 88.18% | -2.27% | +3.63% |
| **NEGATIVE F1** | 78.16% | 83.62% | 78.57% | -5.05% | +0.41% |
| **Clinical Success Rate** | 81.90% | 87.94% | 84.76% | -3.18% | +2.86% |

### Confusion Matrix (3 Models)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Bal. Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 8B Base | 156 | 42 | 102 | 15 | 78.79% | 87.18% | 91.23% | 70.83% | 82.98% | 81.36% |
| SFT (Baseline 8B) | 180 | 18 | 97 | 20 | 90.91% | 82.91% | 90.00% | 84.35% | 86.91% | 87.04% |
| SFT + DPO | 179 | 19 | 88 | 29 | 90.40% | 75.21% | 86.06% | 82.24% | 82.81% | 83.37% |

### Case-Level Transitions

| Outcome | SFT vs. 8B Base | SFT + DPO vs. 8B Base | SFT + DPO vs. SFT |
| :--- | ---: | ---: | ---: |
| **Clinical Wins (Ref ✗ → New ✓)** | 38 | 37 | 7 |
| **Retained (Ref ✓ → New ✓)** | 239 | 230 | 260 |
| **Regressions (Ref ✓ → New ✗)** | 19 (15 FP / 4 FN) | 28 (22 FP / 6 FN) | 17 (12 FP / 5 FN) |
| **Both Erred (Ref ✗ → New ✗)** | 19 | 20 | 31 |
| **Net Clinical Gain (Wins − Reg.)** | +19 (+6.03%) | +9 (+2.86%) | -10 (-3.17%) |

### Track 2 — Semantic Similarity & Open-Diagnosis Metrics

| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **BERTScore Recall (Primary)** | 0.8302 | 0.8579 | 0.8649 | +0.0070 | +0.0347 |
| **BERTScore F1** | 0.8262 | 0.8649 | 0.8583 | -0.0066 | +0.0321 |
| **BERTScore Precision** | 0.8227 | 0.8726 | 0.8521 | -0.0205 | +0.0294 |
| **Presentation Grounding** | 0.5246 | 0.4129 | 0.4619 | +0.0490 | -0.0627 |
| **Open-Diagnosis Precision** | 0.7466 | 0.8325 | 0.7865 | -0.0460 | +0.0399 |
| **Open-Diagnosis Recall** | 0.8032 | 0.8794 | 0.8476 | -0.0318 | +0.0444 |
| **Open-Diagnosis F1** | 0.7639 | 0.8473 | 0.8050 | -0.0423 | +0.0411 |
| **Open-Diagnosis Exact Match** | 69.84% | 79.05% | 73.65% | -5.40% | +3.81% |
| **Avg Hallucinations / Case** | 0.22 | 0.22 | 0.29 | +0.07 | +0.07 |
| **BERTScore Backend** | `roberta-large` | `roberta-large` | `roberta-large` | — | — |

### Track 3 — Protocol Adherence & Lexical Overlap (ROUGE)

| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **3-Part Structure Compliance** | 99.68% | 100.00% | 100.00% | +0.00% | +0.32% |
| **Target Disease Header Match** | 42.22% | 73.97% | 73.02% | -0.95% | +30.80% |
| **Etiologic Subtype Mention** | 90.48% | 96.83% | 99.37% | +2.54% | +8.89% |
| **Joint 3-Part + Label Success** | 81.59% | 87.94% | 84.76% | -3.18% | +3.17% |
| **ROUGE-L Recall** | 0.1932 | 0.2406 | 0.2575 | +0.0169 | +0.0643 |
| **ROUGE-L F1** | 0.1114 | 0.2569 | 0.2259 | -0.0310 | +0.1145 |
| **ROUGE-1 F1** | 0.1847 | 0.3442 | 0.3250 | -0.0192 | +0.1403 |
| **ROUGE-2 F1** | 0.0379 | 0.1309 | 0.1086 | -0.0223 | +0.0707 |

## 3. Per-Disease Breakdown Across All 17 Diseases

*Cells for SFT and SFT + DPO show `Label Acc (Sensitivity / Specificity)`.*

| Disease | N (P/N) | 8B Base Acc | SFT (Baseline 8B) | SFT + DPO | Δ Acc (DPO vs. SFT) |
| :--- | :---: | ---: | :---: | :---: | ---: |
| Aspergillosis | 22 (13/9) | 100.00% | 100.00% (100.00% / 100.00%) | 90.91% (100.00% / 77.78%) | -9.09% |
| Brucellosis | 24 (14/10) | 75.00% | 83.33% (85.71% / 80.00%) | 75.00% (85.71% / 60.00%) | -8.33% |
| COVID-19 | 20 (13/7) | 65.00% | 70.00% (84.62% / 42.86%) | 70.00% (84.62% / 42.86%) | +0.00% |
| Cryptococcosis | 20 (14/6) | 90.00% | 100.00% (100.00% / 100.00%) | 100.00% (100.00% / 100.00%) | +0.00% |
| Cytomegalovirus | 21 (11/10) | 85.71% | 95.24% (100.00% / 90.00%) | 95.24% (100.00% / 90.00%) | +0.00% |
| Dengue | 20 (12/8) | 45.00% | 75.00% (75.00% / 75.00%) | 90.00% (91.67% / 87.50%) | +15.00% |
| Echinococcosis | 22 (14/8) | 90.91% | 95.45% (100.00% / 87.50%) | 90.91% (100.00% / 75.00%) | -4.54% |
| HIV_AIDS | 13 (7/6) | 76.92% | 69.23% (57.14% / 83.33%) | 69.23% (71.43% / 66.67%) | +0.00% |
| Histoplasmosis | 14 (9/5) | 92.86% | 92.86% (100.00% / 80.00%) | 92.86% (100.00% / 80.00%) | +0.00% |
| Leishmaniasis | 24 (14/10) | 100.00% | 95.83% (100.00% / 90.00%) | 95.83% (100.00% / 90.00%) | +0.00% |
| Leprosy | 8 (5/3) | 75.00% | 87.50% (100.00% / 66.67%) | 87.50% (100.00% / 66.67%) | +0.00% |
| Malaria | 20 (13/7) | 80.00% | 70.00% (84.62% / 42.86%) | 60.00% (69.23% / 42.86%) | -10.00% |
| Neurocysticercosis | 9 (6/3) | 88.89% | 88.89% (100.00% / 66.67%) | 88.89% (100.00% / 66.67%) | +0.00% |
| Nocardiosis | 10 (7/3) | 90.00% | 80.00% (85.71% / 66.67%) | 60.00% (71.43% / 33.33%) | -20.00% |
| Pneumocystis | 20 (12/8) | 95.00% | 100.00% (100.00% / 100.00%) | 100.00% (100.00% / 100.00%) | +0.00% |
| Syphilis | 21 (14/7) | 71.43% | 100.00% (100.00% / 100.00%) | 95.24% (100.00% / 85.71%) | -4.76% |
| Tuberculosis | 27 (20/7) | 74.07% | 81.48% (75.00% / 100.00%) | 70.37% (70.00% / 71.43%) | -11.11% |

*Disease-level accuracy vs. SFT across 17 diseases — Improved: 1, Tied: 9, Regressed: 7.*

## 4. Key Takeaways & Recommendation

1. **Direct DPO Impact vs. SFT:** Net clinical gain of **-10 (-3.17%)** cases (7 wins / 17 (12 FP / 5 FN) regressions) directly relative to SFT, shifting Sensitivity -0.51% and Specificity -7.70%.
2. **Overall Lift vs. 8B Base:** SFT + DPO achieved **+9 (+2.86%)** net gain vs. 8B Base (compared to **+19 (+6.03%)** for SFT alone).
3. **Semantic Grounding & Format:** Presentation Grounding changed by **+0.0490** (0.4129 → 0.4619), BERTScore F1 changed by **-0.0066**, and 3-Part Structure Compliance is **100.00%**.
4. **Recommendation:** Keep **`SFT (Baseline 8B)`** (`checkpoints/final_adapter`) as the active checkpoint for now. Inspect `rewards/margins`, `logps/chosen`, and the per-disease regressions below to tune `beta`, `learning_rate`, or `rpo_alpha` (or explore GRPO with explicit FP penalties).
