# QLoRA Fine-Tuning & Evaluation Comparison: Llama-3.1-8B vs. Llama-3.2-3B

Side-by-side comparison of QLoRA supervised fine-tuning (`dataset/train_sft.jsonl`, 1,756 cases) and held-out benchmark evaluation (`dataset/test_benchmark.jsonl`, 315 cases across 17 infectious diseases).

## Run Setup & Experimental Parity

| Setting | 8B Model (`Llama-3.1-8B`) | 3B Model (`Llama-3.2-3B`) |
| :--- | :--- | :--- |
| **Base Model** | `meta-llama/Llama-3.1-8B-Instruct` | `meta-llama/Llama-3.2-3B-Instruct` |
| **Adapter Path** | `/home/koikk/HealthCareAgent/checkpoints/final_adapter` | `/home/koikk/HealthCareAgent/checkpoints_llama32_3b/final_adapter` |
| **Adapter Size** | 96.5 MB | 62.8 MB |
| **Train Candidate Hint** | `False` | `False` |
| **Eval Candidate Hint** | `False` | `False` |
| **Label Filter** | `all` | `all` |
| **QLoRA Config** | 4-bit NF4, `r=16`, `alpha=32`, `epochs=2`, `lr=2e-4` | 4-bit NF4, `r=16`, `alpha=32`, `epochs=2`, `lr=2e-4` |
| **GPU Hardware** | NVIDIA A100-PCIE-40GB (UUID: GPU-d845bc89-502b-9954-b14b-3e51094e9c3a) | NVIDIA A100-PCIE-40GB (UUID: GPU-d845bc89-502b-9954-b14b-3e51094e9c3a) |
| **BERTScore Backend** | `roberta-large` | `roberta-large` |
| **Eval Wall-Clock Time** | 2h 25m 37s (8,737s) | 2h 5m 31s (7,531s) |
| **Generated At** | 2026-12-18 17:51:44 UTC | 2026-12-18 17:51:44 UTC |

## Executive Summary

- **Training Speed & Footprint:** 3B trained **2.82x faster** (19m 19s (1,159s) vs. 54m 30s (3,270s)) with **42% fewer LoRA params** (24.3M vs. 41.9M) and a smaller adapter (62.8 MB vs. 96.5 MB).
- **Training Convergence:** 8B achieved lower final loss (**0.8398** vs. **1.0410**) and higher token accuracy (**77.83%** vs. **74.51%**).
- **Diagnostic Adjudication (FT 8B vs. FT 3B):** Balanced Accuracy **86.91%** vs. **77.91%** (+9.00%); Binary Macro-F1 **87.04%** vs. **77.72%** (+9.32%).
- **Sensitivity vs. Specificity:** POSITIVE Sensitivity **90.91%** vs. **82.32%** (+8.59%); NEGATIVE Specificity **82.91%** vs. **73.50%** (+9.41%).
- **Clinical Adjudication Success & Net Gain:** 8B reached **87.94%** (277/315, net **+19** over 8B base) vs. 3B at **79.05%** (249/315, net **+17** over 3B base).
- **Semantic & Lexical Quality:** BERTScore F1 **0.8649** vs. **0.8579** (+0.0070); ROUGE-L Recall **0.2406** vs. **0.2159**; Avg Hallucinations/Case **0.22** vs. **0.25**.

## 1. Fine-Tuning Comparison (QLoRA SFT — 1,756 Cases, 2 Epochs)

| Metric | Llama-3.1-8B | Llama-3.2-3B | Comparison (8B vs. 3B) |
| :--- | ---: | ---: | ---: |
| Total Parameters | 8,072,204,288 | 3,237,063,680 | 2.49x size |
| Trainable LoRA Parameters | 41,943,040 (0.52%) | 24,313,856 (0.75%) | 1.73x params |
| Saved `final_adapter` Disk Size | 96.5 MB | 62.8 MB | +33.6 MB |
| Training Runtime | 54m 30s (3,270s) | 19m 19s (1,159s) | 3B 2.82x faster |
| Throughput (`train_samples_per_second`) | 1.074 | 3.031 | 3B 2.82x |
| Throughput (`train_steps_per_second`) | 0.067 | 0.190 | 3B 2.84x |
| Average `train_loss` | 1.0070 | 1.2130 | -0.2060 |
| Initial Step Loss (Epoch 0.09) | 1.5400 | 1.8040 | -0.2640 |
| Epoch 1 End Loss | 1.0510 | 1.2300 | -0.1790 |
| Epoch 2 End Loss | 0.8398 | 1.0410 | -0.2012 |
| Epoch 2 End Entropy | 0.8719 | 1.1020 | -0.2301 |
| Initial Token Accuracy | 66.57% | 62.91% | +3.66% |
| Epoch 1 Token Accuracy | 73.77% | 71.15% | +2.62% |
| Epoch 2 Token Accuracy | 77.83% | 74.51% | +3.32% |
| Total Completion Tokens Processed | 3,259,000 | 3,259,000 | Same dataset |

## 2. Held-Out Benchmark Evaluation: Fine-Tuned 8B vs. Fine-Tuned 3B (315 Cases)

### Track 1: Label-Aware Diagnostic Adjudication

| Metric | 8B Fine-Tuned | 3B Fine-Tuned | Delta (8B − 3B) |
| :--- | ---: | ---: | ---: |
| POSITIVE Sensitivity / Recall | 90.91% | 82.32% | +8.59% |
| NEGATIVE Specificity / Rule-Out Accuracy | 82.91% | 73.50% | +9.41% |
| Balanced Accuracy (POS + NEG) | 86.91% | 77.91% | +9.00% |
| Binary Macro-F1 (POS + NEG) | 87.04% | 77.72% | +9.32% |
| POSITIVE F1-Score | 90.45% | 83.16% | +7.29% |
| NEGATIVE F1-Score | 83.62% | 72.27% | +11.35% |
| Clinical Adjudication Success Rate | 87.94% | 79.05% | +8.89% |

### Confusion Matrix (Base & Fine-Tuned for Both Models)

| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Balanced Acc | Macro-F1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 8B Base | 156 | 42 | 102 | 15 | 78.79% | 87.18% | 91.23% | 70.83% | 82.98% | 81.36% |
| **8B Fine-Tuned** | 180 | 18 | 97 | 20 | 90.91% | 82.91% | 90.00% | 84.35% | 86.91% | 87.04% |
| 3B Base | 139 | 59 | 93 | 24 | 70.20% | 79.49% | 85.28% | 61.18% | 74.84% | 73.08% |
| **3B Fine-Tuned** | 163 | 35 | 86 | 31 | 82.32% | 73.50% | 84.02% | 71.07% | 77.91% | 77.72% |

### Track 2: Semantic Similarity, Open-Diagnosis & Grounding

| Metric | 8B Fine-Tuned | 3B Fine-Tuned | Delta (8B − 3B) |
| :--- | ---: | ---: | ---: |
| BERTScore Recall (Length-Fair Primary) | 0.8579 | 0.8507 | +0.0072 |
| BERTScore F1 | 0.8649 | 0.8579 | +0.0070 |
| BERTScore Precision | 0.8726 | 0.8658 | +0.0068 |
| Semantic Presentation Grounding | 0.4129 | 0.4120 | +0.0009 |
| Open Diagnosis Precision | 83.25% | 75.34% | +7.91% |
| Open Diagnosis Recall | 87.94% | 79.05% | +8.89% |
| Open Diagnosis F1 | 84.73% | 76.56% | +8.17% |
| Open Diagnosis Exact Match Rate | 79.05% | 71.75% | +7.30% |
| Avg Hallucinations per Case | 0.22 | 0.25 | -0.03 |
| Evidence-Grounded Reasoning Rate | 100.00% | 100.00% | +0.00% |

### Track 3: Protocol Adherence & Lexical Overlap (ROUGE)

| Metric | 8B Fine-Tuned | 3B Fine-Tuned | Delta (8B − 3B) |
| :--- | ---: | ---: | ---: |
| 3-Part Output Structure Compliance | 100.00% | 100.00% | +0.00% |
| Target Disease Header Match | 73.97% | 71.75% | +2.22% |
| Etiologic Subtype Mention | 96.83% | 96.83% | +0.00% |
| Joint 3-Part Format + Label Success | 87.94% | 79.05% | +8.89% |
| ROUGE-L Recall (Length-Fair) | 0.2406 | 0.2159 | +0.0247 |
| ROUGE-L F1 | 0.2569 | 0.2321 | +0.0248 |
| ROUGE-1 F1 | 0.3442 | 0.3195 | +0.0247 |
| ROUGE-2 F1 | 0.1309 | 0.1049 | +0.0260 |

### Case-Level Transitions (vs. Respective Base Model)

| Transition | 8B | 3B |
| :--- | ---: | ---: |
| Fine-Tuned Corrected Base (Wins) | 38 (12.1%) | 52 (16.5%) |
| Both Base & FT Succeeded | 239 (75.9%) | 197 (62.5%) |
| Base Succeeded, FT Erred (Regressions) | 19 (6.0%) | 35 (11.1%) |
| Both Base & FT Erred | 19 (6.0%) | 31 (9.8%) |
| **Net Clinical Gain** | **+19** (+6.03%) | **+17** (+5.40%) |

## 3. Fine-Tuning Lift Comparison (Base → Fine-Tuned Delta)

| Metric | 8B Base | 8B FT | 8B Lift | 3B Base | 3B FT | 3B Lift |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| POSITIVE Sensitivity | 78.79% | 90.91% | +12.12% | 70.20% | 82.32% | +12.12% |
| NEGATIVE Specificity | 87.18% | 82.91% | -4.27% | 79.49% | 73.50% | -5.99% |
| Balanced Accuracy | 82.98% | 86.91% | +3.93% | 74.84% | 77.91% | +3.07% |
| Binary Macro-F1 | 81.36% | 87.04% | +5.68% | 73.08% | 77.72% | +4.64% |
| Clinical Adjudication Success | 81.90% | 87.94% | +6.04% | 73.65% | 79.05% | +5.40% |
| Target Disease Header Match | 42.22% | 73.97% | +31.75% | 37.78% | 71.75% | +33.97% |
| Open Diagnosis F1 | 76.39% | 84.73% | +8.34% | 70.23% | 76.56% | +6.33% |
| BERTScore F1 | 0.8262 | 0.8649 | +0.0387 | 0.8249 | 0.8579 | +0.0330 |
| ROUGE-L Recall | 0.1932 | 0.2406 | +0.0474 | 0.1826 | 0.2159 | +0.0333 |
| ROUGE-L F1 | 0.1114 | 0.2569 | +0.1455 | 0.1142 | 0.2321 | +0.1179 |
| Avg Hallucinations / Case | 0.22 | 0.22 | +0.00 | 0.20 | 0.25 | +0.05 |

## 4. Per-Disease Breakdown (17 Diseases — Fine-Tuned 8B vs. 3B)

| Disease | N (P/N) | 8B FT Acc | 3B FT Acc | Acc Delta (8B−3B) | 8B Sens / Spec | 3B Sens / Spec | 8B BS-F1 | 3B BS-F1 |
| :--- | :---: | ---: | ---: | ---: | :---: | :---: | ---: | ---: |
| Aspergillosis | 22 (13/9) | 100.00% | 86.36% | +13.64% | 100.00% / 100.00% | 84.62% / 88.89% | 0.8744 | 0.8678 |
| Brucellosis | 24 (14/10) | 83.33% | 70.83% | +12.50% | 85.71% / 80.00% | 78.57% / 60.00% | 0.8609 | 0.8572 |
| COVID-19 | 20 (13/7) | 70.00% | 70.00% | +0.00% | 84.62% / 42.86% | 76.92% / 57.14% | 0.8650 | 0.8585 |
| Cryptococcosis | 20 (14/6) | 100.00% | 95.00% | +5.00% | 100.00% / 100.00% | 92.86% / 100.00% | 0.8674 | 0.8589 |
| Cytomegalovirus | 21 (11/10) | 95.24% | 80.95% | +14.29% | 100.00% / 90.00% | 90.91% / 70.00% | 0.8698 | 0.8617 |
| Dengue | 20 (12/8) | 75.00% | 65.00% | +10.00% | 75.00% / 75.00% | 58.33% / 75.00% | 0.8672 | 0.8632 |
| Echinococcosis | 22 (14/8) | 95.45% | 86.36% | +9.09% | 100.00% / 87.50% | 92.86% / 75.00% | 0.8864 | 0.8751 |
| HIV_AIDS | 13 (7/6) | 69.23% | 76.92% | -7.69% | 57.14% / 83.33% | 57.14% / 100.00% | 0.8411 | 0.8371 |
| Histoplasmosis | 14 (9/5) | 92.86% | 85.71% | +7.15% | 100.00% / 80.00% | 100.00% / 60.00% | 0.8726 | 0.8631 |
| Leishmaniasis | 24 (14/10) | 95.83% | 95.83% | +0.00% | 100.00% / 90.00% | 100.00% / 90.00% | 0.8582 | 0.8611 |
| Leprosy | 8 (5/3) | 87.50% | 50.00% | +37.50% | 100.00% / 66.67% | 60.00% / 33.33% | 0.8531 | 0.8209 |
| Malaria | 20 (13/7) | 70.00% | 70.00% | +0.00% | 84.62% / 42.86% | 84.62% / 42.86% | 0.8592 | 0.8567 |
| Neurocysticercosis | 9 (6/3) | 88.89% | 66.67% | +22.22% | 100.00% / 66.67% | 66.67% / 66.67% | 0.8471 | 0.8455 |
| Nocardiosis | 10 (7/3) | 80.00% | 80.00% | +0.00% | 85.71% / 66.67% | 85.71% / 66.67% | 0.8489 | 0.8374 |
| Pneumocystis | 20 (12/8) | 100.00% | 95.00% | +5.00% | 100.00% / 100.00% | 100.00% / 87.50% | 0.8791 | 0.8685 |
| Syphilis | 21 (14/7) | 100.00% | 80.95% | +19.05% | 100.00% / 100.00% | 85.71% / 71.43% | 0.8751 | 0.8663 |
| Tuberculosis | 27 (20/7) | 81.48% | 66.67% | +14.81% | 75.00% / 100.00% | 65.00% / 71.43% | 0.8505 | 0.8422 |

## 5. Key Takeaways & Trade-Offs

- **Disease-Level Head-to-Head:** Out of 17 diseases, Fine-Tuned 8B outperformed 3B on **12**, 3B outperformed 8B on **1**, and they tied on **4**.
- **Compute Efficiency vs. Diagnostic Ceiling:** Llama-3.2-3B-Instruct cuts QLoRA training time from **54m 30s (3,270s)** to **19m 19s (1,159s)** and adapter storage by ~35%, while Llama-3.1-8B-Instruct achieves **86.91%** Balanced Accuracy / **87.04%** Macro-F1 vs. 3B's **77.91%** / **77.72%**.
- **Disease Identification Without Hint:** Under open-ended prompting, Target Disease Header Match reached **73.97%** (8B FT) vs. **71.75%** (3B FT).
