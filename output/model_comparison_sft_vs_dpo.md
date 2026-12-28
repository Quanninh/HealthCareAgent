# Post-SFT QLoRA DPO Evaluation Report (8B Base → SFT → SFT + DPO)

*Generated: 2026-12-21 21:16:38 UTC*

> **Evaluation Parity:** All three models share `meta-llama/Llama-3.1-8B-Instruct`, held-out benchmark `dataset/test_benchmark.jsonl` (**N = 315**, 198 POSITIVE / 117 NEGATIVE), prompt mode (`--no_candidate_hint`), decoding (`temperature=0.0`, `max_new_tokens=512`), and 8B Base / SFT baseline from Job `3710` (2026-12-18 15:27:36 UTC).

## Executive Summary & DPO Acceptance Checklist

- **Current Best Overall:** **SFT (Baseline 8B)** — Macro-F1 **86.81%** (-0.23% vs. SFT, +5.45% vs. Base), Balanced Accuracy **87.00%** (+0.09% vs. SFT, +4.02% vs. Base).
- **Acceptance Checks Passed:** **2 / 6**
  - [x] **NEGATIVE Specificity > SFT (82.91%):** 84.62% (+1.71%)
  - [ ] **POSITIVE Sensitivity >= 90.00%:** 89.39% (-1.52% vs. SFT)
  - [x] **Balanced Accuracy > SFT (86.91%):** 87.00% (+0.09%)
  - [ ] **Binary Macro-F1 > SFT (87.04%):** 86.81% (-0.23%)
  - [ ] **Presentation Grounding > SFT (0.4129):** 0.4117 (-0.0012)
  - [ ] **3-Part Format Compliance = 100.00%:** 99.68%

## 1. DPO Training & Validation Diagnostics

| Field | Value |
| :--- | :--- |
| **DPO Training Job** | Job `3829` |
| **SFT Starting Adapter** | `/home/koikk/HealthCareAgent/checkpoints/final_adapter` (96.5 MB) |
| **DPO Output Adapter** | `/home/koikk/HealthCareAgent/checkpoints/dpo_8b_sft/final_dpo_adapter` (176.5 MB) |
| **Train / Val Preference Pairs** | 1258 / 143 |
| **Candidate Hint** | `False` |
| **DPO Config** | `beta=0.1, rpo_alpha=0.5, lr=2e-05, epochs=1.0` |
| **Batch / Lengths** | `bs=2, grad_accum=8, max_prompt=1536, max_len=2048` |
| **Trainable / Total Params** | 41,943,040 / 8,114,147,328 (0.5169%) |
| **Training Runtime** | 28m 59s (1,739s) |
| **Avg / Final Train Loss** | 0.4444 / 0.3735 |
| **Final Train `rewards/margins`** | 9.0500 |
| **Final Train `rewards/accuracies`** | 100.00% |
| **Best Val `eval_loss`** | 0.3848 |
| **Best Val `eval_rewards/margins`** | 9.1530 |
| **Best Val `eval_rewards/accuracies`** | 100.00% |

### Validation Progression (`dataset/val_dpo.jsonl`)

| Epoch | `eval_loss` | `eval_rewards/margins` | `eval_rewards/accuracies` | `eval_logps/chosen` | `eval_logps/rejected` |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0.318 | 0.3929 | 11.2900 | 100.00% | -141.30 | -372.80 |
| 0.636 | 0.3850 | 9.1900 | 100.00% | -138.20 | -348.70 |
| 0.954 | 0.3848 ⭐ *(best)* | 9.1530 | 100.00% | -138.10 | -348.30 |
| 1.000 | 0.3848 ⭐ *(best)* | 9.1550 | 100.00% | -138.10 | -348.30 |

## 2. Held-Out Benchmark Comparison (8B Base → SFT → SFT + DPO)

### Track 1 — Label-Aware Diagnostic Adjudication

| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **Balanced Accuracy** | 82.98% | 86.91% | 87.00% | +0.09% | +4.02% |
| **Macro-F1** | 81.36% | 87.04% | 86.81% | -0.23% | +5.45% |
| **Overall Label Accuracy** | 81.90% | 87.94% | 87.62% | -0.32% | +5.72% |
| **POSITIVE Sensitivity / Recall** | 78.79% | 90.91% | 89.39% | -1.52% | +10.60% |
| **NEGATIVE Specificity (Rule-Out)** | 87.18% | 82.91% | 84.62% | +1.71% | -2.56% |
| **POSITIVE F1** | 84.55% | 90.45% | 90.08% | -0.37% | +5.53% |
| **NEGATIVE F1** | 78.16% | 83.62% | 83.54% | -0.08% | +5.38% |
| **Clinical Success Rate** | 81.90% | 87.94% | 87.62% | -0.32% | +5.72% |

### Confusion Matrix (3 Models)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Bal. Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 8B Base | 156 | 42 | 102 | 15 | 78.79% | 87.18% | 91.23% | 70.83% | 82.98% | 81.36% |
| SFT (Baseline 8B) | 180 | 18 | 97 | 20 | 90.91% | 82.91% | 90.00% | 84.35% | 86.91% | 87.04% |
| SFT + DPO | 177 | 21 | 99 | 18 | 89.39% | 84.62% | 90.77% | 82.50% | 87.00% | 86.81% |

### Case-Level Transitions

| Outcome | SFT vs. 8B Base | SFT + DPO vs. 8B Base | SFT + DPO vs. SFT |
| :--- | ---: | ---: | ---: |
| **Clinical Wins (Ref ✗ → New ✓)** | 38 | 39 | 6 |
| **Retained (Ref ✓ → New ✓)** | 239 | 237 | 270 |
| **Regressions (Ref ✓ → New ✗)** | 19 (15 FP / 4 FN) | 21 (15 FP / 6 FN) | 7 (3 FP / 4 FN) |
| **Both Erred (Ref ✗ → New ✗)** | 19 | 18 | 32 |
| **Net Clinical Gain (Wins − Reg.)** | +19 (+6.03%) | +18 (+5.71%) | -1 (-0.32%) |

### Track 2 — Semantic Similarity & Open-Diagnosis Metrics

| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **BERTScore Recall (Primary)** | 0.8302 | 0.8579 | 0.8582 | +0.0003 | +0.0280 |
| **BERTScore F1** | 0.8262 | 0.8649 | 0.8638 | -0.0011 | +0.0376 |
| **BERTScore Precision** | 0.8227 | 0.8726 | 0.8699 | -0.0027 | +0.0472 |
| **Presentation Grounding** | 0.5246 | 0.4129 | 0.4117 | -0.0012 | -0.1129 |
| **Open-Diagnosis Precision** | 0.7466 | 0.8325 | 0.8312 | -0.0013 | +0.0846 |
| **Open-Diagnosis Recall** | 0.8032 | 0.8794 | 0.8762 | -0.0032 | +0.0730 |
| **Open-Diagnosis F1** | 0.7639 | 0.8473 | 0.8460 | -0.0013 | +0.0821 |
| **Open-Diagnosis Exact Match** | 69.84% | 79.05% | 78.73% | -0.32% | +8.89% |
| **Avg Hallucinations / Case** | 0.22 | 0.22 | 0.19 | -0.03 | -0.03 |
| **BERTScore Backend** | `roberta-large` | `roberta-large` | `roberta-large` | — | — |

### Track 3 — Protocol Adherence & Lexical Overlap (ROUGE)

| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **3-Part Structure Compliance** | 99.68% | 100.00% | 99.68% | -0.32% | +0.00% |
| **Target Disease Header Match** | 42.22% | 73.97% | 73.97% | +0.00% | +31.75% |
| **Etiologic Subtype Mention** | 90.48% | 96.83% | 97.78% | +0.95% | +7.30% |
| **Joint 3-Part + Label Success** | 81.59% | 87.94% | 87.62% | -0.32% | +6.03% |
| **ROUGE-L Recall** | 0.1932 | 0.2406 | 0.2358 | -0.0048 | +0.0426 |
| **ROUGE-L F1** | 0.1114 | 0.2569 | 0.2506 | -0.0063 | +0.1392 |
| **ROUGE-1 F1** | 0.1847 | 0.3442 | 0.3418 | -0.0024 | +0.1571 |
| **ROUGE-2 F1** | 0.0379 | 0.1309 | 0.1271 | -0.0038 | +0.0892 |

## 3. Per-Disease Breakdown Across All 17 Diseases

*Cells for SFT and SFT + DPO show `Label Acc (Sensitivity / Specificity)`.*

| Disease | N (P/N) | 8B Base Acc | SFT (Baseline 8B) | SFT + DPO | Δ Acc (DPO vs. SFT) |
| :--- | :---: | ---: | :---: | :---: | ---: |
| Aspergillosis | 22 (13/9) | 100.00% | 100.00% (100.00% / 100.00%) | 95.45% (100.00% / 88.89%) | -4.55% |
| Brucellosis | 24 (14/10) | 75.00% | 83.33% (85.71% / 80.00%) | 79.17% (85.71% / 70.00%) | -4.16% |
| COVID-19 | 20 (13/7) | 65.00% | 70.00% (84.62% / 42.86%) | 70.00% (76.92% / 57.14%) | +0.00% |
| Cryptococcosis | 20 (14/6) | 90.00% | 100.00% (100.00% / 100.00%) | 100.00% (100.00% / 100.00%) | +0.00% |
| Cytomegalovirus | 21 (11/10) | 85.71% | 95.24% (100.00% / 90.00%) | 90.48% (100.00% / 80.00%) | -4.76% |
| Dengue | 20 (12/8) | 45.00% | 75.00% (75.00% / 75.00%) | 75.00% (75.00% / 75.00%) | +0.00% |
| Echinococcosis | 22 (14/8) | 90.91% | 95.45% (100.00% / 87.50%) | 100.00% (100.00% / 100.00%) | +4.55% |
| HIV_AIDS | 13 (7/6) | 76.92% | 69.23% (57.14% / 83.33%) | 84.62% (71.43% / 100.00%) | +15.39% |
| Histoplasmosis | 14 (9/5) | 92.86% | 92.86% (100.00% / 80.00%) | 92.86% (100.00% / 80.00%) | +0.00% |
| Leishmaniasis | 24 (14/10) | 100.00% | 95.83% (100.00% / 90.00%) | 95.83% (100.00% / 90.00%) | +0.00% |
| Leprosy | 8 (5/3) | 75.00% | 87.50% (100.00% / 66.67%) | 75.00% (80.00% / 66.67%) | -12.50% |
| Malaria | 20 (13/7) | 80.00% | 70.00% (84.62% / 42.86%) | 75.00% (84.62% / 57.14%) | +5.00% |
| Neurocysticercosis | 9 (6/3) | 88.89% | 88.89% (100.00% / 66.67%) | 100.00% (100.00% / 100.00%) | +11.11% |
| Nocardiosis | 10 (7/3) | 90.00% | 80.00% (85.71% / 66.67%) | 70.00% (71.43% / 66.67%) | -10.00% |
| Pneumocystis | 20 (12/8) | 95.00% | 100.00% (100.00% / 100.00%) | 100.00% (100.00% / 100.00%) | +0.00% |
| Syphilis | 21 (14/7) | 71.43% | 100.00% (100.00% / 100.00%) | 95.24% (92.86% / 100.00%) | -4.76% |
| Tuberculosis | 27 (20/7) | 74.07% | 81.48% (75.00% / 100.00%) | 81.48% (75.00% / 100.00%) | +0.00% |

*Disease-level accuracy vs. SFT across 17 diseases — Improved: 4, Tied: 7, Regressed: 6.*

## 4. Key Takeaways & Recommendation

1. **Direct DPO Impact vs. SFT:** Net clinical gain of **-1 (-0.32%)** cases (6 wins / 7 (3 FP / 4 FN) regressions) directly relative to SFT, shifting Sensitivity -1.52% and Specificity +1.71%.
2. **Overall Lift vs. 8B Base:** SFT + DPO achieved **+18 (+5.71%)** net gain vs. 8B Base (compared to **+19 (+6.03%)** for SFT alone).
3. **Semantic Grounding & Format:** Presentation Grounding changed by **-0.0012** (0.4129 → 0.4117), BERTScore F1 changed by **-0.0011**, and 3-Part Structure Compliance is **99.68%**.
4. **Recommendation:** Keep **`SFT (Baseline 8B)`** (`checkpoints/final_adapter`) as the active checkpoint for now. Inspect `rewards/margins`, `logps/chosen`, and the per-disease regressions below to tune `beta`, `learning_rate`, or `rpo_alpha` (or explore GRPO with explicit FP penalties).
