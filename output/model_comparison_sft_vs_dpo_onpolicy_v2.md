# Post-SFT QLoRA DPO Evaluation Report (8B Base → SFT → SFT + DPO)

*Generated: 2026-12-28 04:50:51 UTC*

> **Evaluation Parity:** All three models share `meta-llama/Llama-3.1-8B-Instruct`, held-out benchmark `dataset/test_benchmark.jsonl` (**N = 315**, 198 POSITIVE / 117 NEGATIVE), prompt mode (`--no_candidate_hint`), decoding (`temperature=0.0`, `max_new_tokens=512`), and 8B Base / SFT baseline from Job `3710` (2026-12-18 15:27:36 UTC).

## Executive Summary & DPO Acceptance Checklist

- **Current Best Overall:** **SFT + DPO** — Macro-F1 **87.08%** (+0.04% vs. SFT, +5.72% vs. Base), Balanced Accuracy **87.08%** (+0.17% vs. SFT, +4.10% vs. Base).
- **Acceptance Checks Passed:** **6 / 6**
  - [x] **NEGATIVE Specificity > SFT (82.91%):** 83.76% (+0.85%)
  - [x] **POSITIVE Sensitivity >= 90.00%:** 90.40% (-0.51% vs. SFT)
  - [x] **Balanced Accuracy > SFT (86.91%):** 87.08% (+0.17%)
  - [x] **Binary Macro-F1 > SFT (87.04%):** 87.08% (+0.04%)
  - [x] **Presentation Grounding > SFT (0.4129):** 0.4146 (+0.0017)
  - [x] **3-Part Format Compliance = 100.00%:** 100.00%

## 1. DPO Training & Validation Diagnostics

| Field | Value |
| :--- | :--- |
| **DPO Training Job** | Job `4713` |
| **SFT Starting Adapter** | `/home/koikk/HealthCareAgent/checkpoints/final_adapter` (96.5 MB) |
| **DPO Output Adapter** | `/home/koikk/HealthCareAgent/checkpoints/dpo_onpolicy_v2_8b_sft/final_dpo_adapter` (176.5 MB) |
| **Train / Val Preference Pairs** | 421 / 47 |
| **Candidate Hint** | `False` |
| **DPO Config** | `beta=0.2, rpo_alpha=0.1, lr=5e-06, epochs=1.0` |
| **Batch / Lengths** | `bs=2, grad_accum=8, max_prompt=1536, max_len=2048` |
| **Trainable / Total Params** | 41,943,040 / 8,114,147,328 (0.5169%) |
| **Training Runtime** | 9m 27s (567s) |
| **Avg / Final Train Loss** | 0.7022 / 0.6561 |
| **Final Train `rewards/margins`** | 0.2385 |
| **Final Train `rewards/accuracies`** | 95.00% |
| **Best Val `eval_loss`** | 0.6381 |
| **Best Val `eval_rewards/margins`** | 0.2902 |
| **Best Val `eval_rewards/accuracies`** | 97.92% |

### Validation Progression (`dataset/val_dpo.jsonl`)

| Epoch | `eval_loss` | `eval_rewards/margins` | `eval_rewards/accuracies` | `eval_logps/chosen` | `eval_logps/rejected` |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0.341 | 0.7344 | 0.0715 | 75.00% | -126.80 | -100.30 |
| 0.682 | 0.6492 | 0.2607 | 95.83% | -126.90 | -101.30 |
| 1.000 | 0.6381 ⭐ *(best)* | 0.2902 | 97.92% | -126.90 | -101.40 |

## 2. Held-Out Benchmark Comparison (8B Base → SFT → SFT + DPO)

### Track 1 — Label-Aware Diagnostic Adjudication

| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **Balanced Accuracy** | 82.98% | 86.91% | 87.08% | +0.17% | +4.10% |
| **Macro-F1** | 81.36% | 87.04% | 87.08% | +0.04% | +5.72% |
| **Overall Label Accuracy** | 81.90% | 87.94% | 87.94% | +0.00% | +6.04% |
| **POSITIVE Sensitivity / Recall** | 78.79% | 90.91% | 90.40% | -0.51% | +11.61% |
| **NEGATIVE Specificity (Rule-Out)** | 87.18% | 82.91% | 83.76% | +0.85% | -3.42% |
| **POSITIVE F1** | 84.55% | 90.45% | 90.40% | -0.05% | +5.85% |
| **NEGATIVE F1** | 78.16% | 83.62% | 83.76% | +0.14% | +5.60% |
| **Clinical Success Rate** | 81.90% | 87.94% | 87.94% | +0.00% | +6.04% |

### Confusion Matrix (3 Models)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Bal. Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 8B Base | 156 | 42 | 102 | 15 | 78.79% | 87.18% | 91.23% | 70.83% | 82.98% | 81.36% |
| SFT (Baseline 8B) | 180 | 18 | 97 | 20 | 90.91% | 82.91% | 90.00% | 84.35% | 86.91% | 87.04% |
| SFT + DPO | 179 | 19 | 98 | 19 | 90.40% | 83.76% | 90.40% | 83.76% | 87.08% | 87.08% |

### Case-Level Transitions

| Outcome | SFT vs. 8B Base | SFT + DPO vs. 8B Base | SFT + DPO vs. SFT |
| :--- | ---: | ---: | ---: |
| **Clinical Wins (Ref ✗ → New ✓)** | 38 | 38 | 2 |
| **Retained (Ref ✓ → New ✓)** | 239 | 239 | 275 |
| **Regressions (Ref ✓ → New ✗)** | 19 (15 FP / 4 FN) | 19 (15 FP / 4 FN) | 2 (1 FP / 1 FN) |
| **Both Erred (Ref ✗ → New ✗)** | 19 | 19 | 36 |
| **Net Clinical Gain (Wins − Reg.)** | +19 (+6.03%) | +19 (+6.03%) | +0 (+0.00%) |

### Track 2 — Semantic Similarity & Open-Diagnosis Metrics

| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **BERTScore Recall (Primary)** | 0.8302 | 0.8579 | 0.8586 | +0.0007 | +0.0284 |
| **BERTScore F1** | 0.8262 | 0.8649 | 0.8650 | +0.0001 | +0.0388 |
| **BERTScore Precision** | 0.8227 | 0.8726 | 0.8719 | -0.0007 | +0.0492 |
| **Presentation Grounding** | 0.5246 | 0.4129 | 0.4146 | +0.0017 | -0.1100 |
| **Open-Diagnosis Precision** | 0.7466 | 0.8325 | 0.8360 | +0.0035 | +0.0894 |
| **Open-Diagnosis Recall** | 0.8032 | 0.8794 | 0.8794 | +0.0000 | +0.0762 |
| **Open-Diagnosis F1** | 0.7639 | 0.8473 | 0.8497 | +0.0024 | +0.0858 |
| **Open-Diagnosis Exact Match** | 69.84% | 79.05% | 79.68% | +0.63% | +9.84% |
| **Avg Hallucinations / Case** | 0.22 | 0.22 | 0.20 | -0.02 | -0.02 |
| **BERTScore Backend** | `roberta-large` | `roberta-large` | `roberta-large` | — | — |

### Track 3 — Protocol Adherence & Lexical Overlap (ROUGE)

| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **3-Part Structure Compliance** | 99.68% | 100.00% | 100.00% | +0.00% | +0.32% |
| **Target Disease Header Match** | 42.22% | 73.97% | 73.65% | -0.32% | +31.43% |
| **Etiologic Subtype Mention** | 90.48% | 96.83% | 97.78% | +0.95% | +7.30% |
| **Joint 3-Part + Label Success** | 81.59% | 87.94% | 87.94% | +0.00% | +6.35% |
| **ROUGE-L Recall** | 0.1932 | 0.2406 | 0.2398 | -0.0008 | +0.0466 |
| **ROUGE-L F1** | 0.1114 | 0.2569 | 0.2544 | -0.0025 | +0.1430 |
| **ROUGE-1 F1** | 0.1847 | 0.3442 | 0.3432 | -0.0010 | +0.1585 |
| **ROUGE-2 F1** | 0.0379 | 0.1309 | 0.1282 | -0.0027 | +0.0903 |

## 3. Per-Disease Breakdown Across All 17 Diseases

*Cells for SFT and SFT + DPO show `Label Acc (Sensitivity / Specificity)`.*

| Disease | N (P/N) | 8B Base Acc | SFT (Baseline 8B) | SFT + DPO | Δ Acc (DPO vs. SFT) |
| :--- | :---: | ---: | :---: | :---: | ---: |
| Aspergillosis | 22 (13/9) | 100.00% | 100.00% (100.00% / 100.00%) | 100.00% (100.00% / 100.00%) | +0.00% |
| Brucellosis | 24 (14/10) | 75.00% | 83.33% (85.71% / 80.00%) | 79.17% (85.71% / 70.00%) | -4.16% |
| COVID-19 | 20 (13/7) | 65.00% | 70.00% (84.62% / 42.86%) | 70.00% (84.62% / 42.86%) | +0.00% |
| Cryptococcosis | 20 (14/6) | 90.00% | 100.00% (100.00% / 100.00%) | 100.00% (100.00% / 100.00%) | +0.00% |
| Cytomegalovirus | 21 (11/10) | 85.71% | 95.24% (100.00% / 90.00%) | 95.24% (100.00% / 90.00%) | +0.00% |
| Dengue | 20 (12/8) | 45.00% | 75.00% (75.00% / 75.00%) | 75.00% (75.00% / 75.00%) | +0.00% |
| Echinococcosis | 22 (14/8) | 90.91% | 95.45% (100.00% / 87.50%) | 95.45% (100.00% / 87.50%) | +0.00% |
| HIV_AIDS | 13 (7/6) | 76.92% | 69.23% (57.14% / 83.33%) | 69.23% (57.14% / 83.33%) | +0.00% |
| Histoplasmosis | 14 (9/5) | 92.86% | 92.86% (100.00% / 80.00%) | 92.86% (100.00% / 80.00%) | +0.00% |
| Leishmaniasis | 24 (14/10) | 100.00% | 95.83% (100.00% / 90.00%) | 95.83% (100.00% / 90.00%) | +0.00% |
| Leprosy | 8 (5/3) | 75.00% | 87.50% (100.00% / 66.67%) | 87.50% (100.00% / 66.67%) | +0.00% |
| Malaria | 20 (13/7) | 80.00% | 70.00% (84.62% / 42.86%) | 75.00% (84.62% / 57.14%) | +5.00% |
| Neurocysticercosis | 9 (6/3) | 88.89% | 88.89% (100.00% / 66.67%) | 100.00% (100.00% / 100.00%) | +11.11% |
| Nocardiosis | 10 (7/3) | 90.00% | 80.00% (85.71% / 66.67%) | 80.00% (85.71% / 66.67%) | +0.00% |
| Pneumocystis | 20 (12/8) | 95.00% | 100.00% (100.00% / 100.00%) | 100.00% (100.00% / 100.00%) | +0.00% |
| Syphilis | 21 (14/7) | 71.43% | 100.00% (100.00% / 100.00%) | 95.24% (92.86% / 100.00%) | -4.76% |
| Tuberculosis | 27 (20/7) | 74.07% | 81.48% (75.00% / 100.00%) | 81.48% (75.00% / 100.00%) | +0.00% |

*Disease-level accuracy vs. SFT across 17 diseases — Improved: 2, Tied: 13, Regressed: 2.*

## 4. Key Takeaways & Recommendation

1. **Direct DPO Impact vs. SFT:** Net clinical gain of **+0 (+0.00%)** cases (2 wins / 2 (1 FP / 1 FN) regressions) directly relative to SFT, shifting Sensitivity -0.51% and Specificity +0.85%.
2. **Overall Lift vs. 8B Base:** SFT + DPO achieved **+19 (+6.03%)** net gain vs. 8B Base (compared to **+19 (+6.03%)** for SFT alone).
3. **Semantic Grounding & Format:** Presentation Grounding changed by **+0.0017** (0.4129 → 0.4146), BERTScore F1 changed by **+0.0001**, and 3-Part Structure Compliance is **100.00%**.
4. **Recommendation:** Promote **`SFT + DPO`** (`final_dpo_adapter`) as the new best 8B checkpoint. Consider sweeping `beta` (`0.05`–`0.2`) or `rpo_alpha` (`0.25`–`1.0`) to push specificity and grounding further.
