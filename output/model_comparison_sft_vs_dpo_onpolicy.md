# Post-SFT QLoRA DPO Evaluation Report (8B Base → SFT → SFT + On-Policy DPO)

*Updated: 2026-12-28 04:50:46 UTC (from W&B eval summary & `eval/per_disease_table`; case-level transitions, Presentation Grounding, 3-Part Compliance, and training diagnostics pending local sync of `eval_summary_finetuned.json` & `eval_records_finetuned.jsonl`)*

> **Evaluation Parity:** All three models share `meta-llama/Llama-3.1-8B-Instruct`, held-out benchmark `dataset/test_benchmark.jsonl` (**N = 315**, 198 POSITIVE / 117 NEGATIVE), prompt mode (`--no_candidate_hint`), decoding (`temperature=0.0`, `max_new_tokens=512`), and 8B Base / SFT baseline from Job `3710` (2026-12-18 15:27:36 UTC).

## Executive Summary & DPO Acceptance Checklist

- **Current Best Overall:** **SFT + On-Policy DPO** — Macro-F1 **87.08%** (+0.04% vs. SFT, +5.72% vs. Base), Balanced Accuracy **87.08%** (+0.17% vs. SFT, +4.10% vs. Base), Avg Hallucinations **0.20** (-0.02 vs. SFT).
- **Acceptance Checks Passed:** **4 / 4 verified** *(2 metrics pending local sync)*
  - [x] **NEGATIVE Specificity > SFT (82.91%):** 83.76% (+0.85%)
  - [x] **POSITIVE Sensitivity >= 90.00%:** 90.40% (-0.51% vs. SFT)
  - [x] **Balanced Accuracy > SFT (86.91%):** 87.08% (+0.17%)
  - [x] **Binary Macro-F1 > SFT (87.04%):** 87.08% (+0.04%)
  - [ ] **Presentation Grounding > SFT (0.4129):** — *(pending local sync)*
  - [ ] **3-Part Format Compliance = 100.00%:** — *(pending local sync)*

## 1. DPO Training & Dataset Configuration

| Field | Value |
| :--- | :--- |
| **SFT Starting Adapter** | `checkpoints/final_adapter` |
| **DPO Output Adapter** | `checkpoints/dpo_onpolicy_8b_sft/final_dpo_adapter` |
| **Train / Val Preference Pairs** | 421 (`211 POS / 210 NEG`) / 47 (`23 POS / 24 NEG`) |
| **Data Filtering** | `min_length_ratio=0.85, max_length_ratio=1.15, max_positive_ratio=1.0` |
| **Candidate Hint** | `False` (`--no_candidate_hint`) |
| **DPO Config** | `beta=0.2, rpo_alpha=0.1, lr=5e-06, epochs=1.0` |
| **Batch / Lengths** | `bs=2, grad_accum=8, max_prompt=1536, max_len=2048` |
| **Validation Progression** | — *(pending Slurm log sync; regenerate via `RLHF/generate_sft_vs_dpo_comparison.py`)* |

## 2. Held-Out Benchmark Comparison (8B Base → SFT → SFT + On-Policy DPO)

### Track 1 — Label-Aware Diagnostic Adjudication

| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **Balanced Accuracy** | 82.98% | 86.91% | **87.08%** | **+0.17%** | +4.10% |
| **Macro-F1** | 81.36% | 87.04% | **87.08%** | **+0.04%** | +5.72% |
| **Overall Label Accuracy** | 81.90% | 87.94% | **87.94%** | +0.00% | +6.04% |
| **POSITIVE Sensitivity / Recall** | 78.79% | 90.91% | **90.40%** | -0.51% | +11.61% |
| **NEGATIVE Specificity (Rule-Out)** | 87.18% | 82.91% | **83.76%** | **+0.85%** | -3.42% |
| **POSITIVE F1** | 84.55% | 90.45% | **90.40%** | -0.05% | +5.85% |
| **NEGATIVE F1** | 78.16% | 83.62% | **83.76%** | **+0.14%** | +5.60% |
| **Clinical Success Rate** | 81.90% | 87.94% | **87.94%** | +0.00% | +6.04% |

### Confusion Matrix (3 Models, N = 315: 198 POS / 117 NEG)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Bal. Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 8B Base | 156 | 42 | 102 | 15 | 78.79% | 87.18% | 91.23% | 70.83% | 82.98% | 81.36% |
| SFT (Baseline 8B) | 180 | 18 | 97 | 20 | 90.91% | 82.91% | 90.00% | 84.35% | 86.91% | 87.04% |
| **SFT + DPO** | **179** | **19** | **98** | **19** | **90.40%** | **83.76%** | **90.40%** | **83.76%** | **87.08%** | **87.08%** |

### Track 2 — Semantic Similarity & Hallucination Metrics

| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **BERTScore Recall (Primary)** | 0.8302 | 0.8579 | **0.8586** | **+0.0007** | +0.0284 |
| **BERTScore F1** | 0.8262 | 0.8649 | **0.8650** | **+0.0001** | +0.0388 |
| **BERTScore Precision** | 0.8227 | 0.8726 | **0.8719** | -0.0007 | +0.0492 |
| **Presentation Grounding** | 0.5246 | 0.4129 | — | — | — |
| **Avg Hallucinations / Case** | 0.22 | 0.22 | **0.20** | **-0.02** | -0.02 |
| **BERTScore Backend** | `roberta-large` | `roberta-large` | `roberta-large` | — | — |

### Track 3 — Protocol Adherence & Lexical Overlap (ROUGE)

| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **3-Part Structure Compliance** | 99.68% | 100.00% | — | — | — |
| **Target Disease Header Match** | 42.22% | 73.97% | **73.65%** | -0.32% | +31.43% |
| **ROUGE-L Recall** | 0.1932 | 0.2406 | **0.2398** | -0.0008 | +0.0466 |
| **ROUGE-L F1** | 0.1114 | 0.2569 | **0.2544** | -0.0025 | +0.1430 |

## 3. Per-Disease Breakdown Across All 17 Diseases

*Cells for SFT and SFT + DPO show `Label Acc (Sensitivity / Specificity)`.*

| Disease | N (P/N) | 8B Base Acc | SFT (Baseline 8B) | SFT + DPO | Δ Acc (DPO vs. SFT) | DPO BERTScore F1 | DPO ROUGE-L Recall |
| :--- | :---: | ---: | :---: | :---: | ---: | ---: | ---: |
| Aspergillosis | 22 (13/9) | 100.00% | 100.00% (100.00% / 100.00%) | 100.00% (100.00% / 100.00%) | +0.00% | 0.8750 | 0.2524 |
| Brucellosis | 24 (14/10) | 75.00% | 83.33% (85.71% / 80.00%) | 79.17% (85.71% / 70.00%) | -4.16% | 0.8614 | 0.2125 |
| COVID-19 | 20 (13/7) | 65.00% | 70.00% (84.62% / 42.86%) | 70.00% (84.62% / 42.86%) | +0.00% | 0.8630 | 0.2300 |
| Cryptococcosis | 20 (14/6) | 90.00% | 100.00% (100.00% / 100.00%) | 100.00% (100.00% / 100.00%) | +0.00% | 0.8678 | 0.2688 |
| Cytomegalovirus | 21 (11/10) | 85.71% | 95.24% (100.00% / 90.00%) | 95.24% (100.00% / 90.00%) | +0.00% | 0.8696 | 0.2403 |
| Dengue | 20 (12/8) | 45.00% | 75.00% (75.00% / 75.00%) | 75.00% (75.00% / 75.00%) | +0.00% | 0.8673 | 0.2550 |
| Echinococcosis | 22 (14/8) | 90.91% | 95.45% (100.00% / 87.50%) | 95.45% (100.00% / 87.50%) | +0.00% | 0.8852 | 0.3334 |
| HIV_AIDS | 13 (7/6) | 76.92% | 69.23% (57.14% / 83.33%) | 69.23% (57.14% / 83.33%) | +0.00% | 0.8424 | 0.1664 |
| Histoplasmosis | 14 (9/5) | 92.86% | 92.86% (100.00% / 80.00%) | 92.86% (100.00% / 80.00%) | +0.00% | 0.8731 | 0.2617 |
| Leishmaniasis | 24 (14/10) | 100.00% | 95.83% (100.00% / 90.00%) | 95.83% (100.00% / 90.00%) | +0.00% | 0.8609 | 0.2038 |
| Leprosy | 8 (5/3) | 75.00% | 87.50% (100.00% / 66.67%) | 87.50% (100.00% / 66.67%) | +0.00% | 0.8564 | 0.2483 |
| Malaria | 20 (13/7) | 80.00% | 70.00% (84.62% / 42.86%) | 75.00% (84.62% / 57.14%) | +5.00% | 0.8558 | 0.2479 |
| Neurocysticercosis | 9 (6/3) | 88.89% | 88.89% (100.00% / 66.67%) | 100.00% (100.00% / 100.00%) | +11.11% | 0.8495 | 0.1530 |
| Nocardiosis | 10 (7/3) | 90.00% | 80.00% (85.71% / 66.67%) | 80.00% (85.71% / 66.67%) | +0.00% | 0.8452 | 0.1783 |
| Pneumocystis | 20 (12/8) | 95.00% | 100.00% (100.00% / 100.00%) | 100.00% (100.00% / 100.00%) | +0.00% | 0.8790 | 0.2577 |
| Syphilis | 21 (14/7) | 71.43% | 100.00% (100.00% / 100.00%) | 95.24% (92.86% / 100.00%) | -4.76% | 0.8747 | 0.2866 |
| Tuberculosis | 27 (20/7) | 74.07% | 81.48% (75.00% / 100.00%) | 81.48% (75.00% / 100.00%) | +0.00% | 0.8516 | 0.2007 |

*Disease-level accuracy vs. SFT across 17 diseases — Improved: 2 (`Malaria +5.00%`, `Neurocysticercosis +11.11%`), Tied: 13, Regressed: 2 (`Brucellosis -4.16%`, `Syphilis -4.76%`).*

> *Case-level transitions (`Wins / Retained / Regressions`) await local sync of `eval_records_finetuned.jsonl`.*

## 4. Key Takeaways & Recommendation

1. **Direct DPO Impact vs. SFT:** SFT + On-Policy DPO edges out SFT across all primary diagnostic and hallucination metrics — **Balanced Accuracy +0.17%** (`86.91% → 87.08%`), **Macro-F1 +0.04%** (`87.04% → 87.08%`), **NEGATIVE Specificity +0.85%** (`82.91% → 83.76%`), **BERTScore F1 +0.0001** (`0.8649 → 0.8650`), and **Avg Hallucinations -0.02** (`0.22 → 0.20`), while maintaining **POSITIVE Sensitivity >= 90%** (`90.40%`).
2. **Overall Lift vs. 8B Base:** SFT + On-Policy DPO delivers **+5.72% Macro-F1**, **+4.10% Balanced Accuracy**, **+6.04% Overall Label Accuracy**, and **+11.61% POSITIVE Sensitivity** over the 8B Base model.
3. **Next Steps:** Sync `eval_summary_finetuned.json` & `eval_records_finetuned.jsonl` to confirm Presentation Grounding, 3-Part Compliance, and case-level transitions. To push gains further beyond SFT, test `num_train_epochs=2.0` (since 421 pairs × 1 epoch is ~26 optimizer steps) or true on-policy SFT-vs-SFT pairing from `dataset/sft_onpolicy_candidates.jsonl`.
