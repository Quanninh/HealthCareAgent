# 4-Way Clinical Evaluation Comparison: Base vs. SFT vs. LightRAG

*Generated: 2026-12-28 07:38:36 UTC*

## Run Metadata

| Field | No-RAG Baseline | LightRAG Hybrid |
| :--- | :--- | :--- |
| **Base Model** | `meta-llama/Llama-3.1-8B-Instruct` | `meta-llama/Llama-3.1-8B-Instruct` |
| **Adapter Path** | `/home/koikk/HealthCareAgent/checkpoints/final_adapter` | `/home/koikk/Project/HealthCareAgent/checkpoints/final_adapter` |
| **Dataset** | `dataset/test_benchmark.jsonl` | `dataset/test_benchmark.jsonl` |
| **Cases Evaluated** | 315 | 315 |
| **LightRAG Mode / Budget** | — | `mix` / `max_total_tokens=1500` |
| **LightRAG Working Dir** | — | `/home/koikk/Project/HealthCareAgent/lightrag_rag_kb_wd` |

## Executive Summary

- **Best Binary Macro-F1:** **SFT (No RAG)** (87.04%)
- **Best Balanced Accuracy:** **SFT (No RAG)** (86.91%)
- **Best POSITIVE Sensitivity:** **SFT (No RAG)** (90.91%)
- **Best NEGATIVE Specificity:** **Base + LightRAG** (88.03%)
- **Best BERTScore F1:** **SFT (No RAG)** (0.8649)
- **LightRAG Impact on Base (Macro-F1):** -6.06%
- **LightRAG Impact on SFT (Macro-F1):** -9.81%
- **SFT + LightRAG vs. Base (No RAG) (Macro-F1):** -4.13%

## 1. Clinical Diagnostic Adjudication (Track 1)

| Metric | Base (No RAG) | SFT (No RAG) | Base + LightRAG | SFT + LightRAG | Δ(Base+RAG − Base) | Δ(SFT+RAG − SFT) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| POSITIVE Sensitivity / Recall | 78.79% | 90.91% | 68.18% | 74.24% | -10.61% | -16.67% |
| NEGATIVE Specificity / Rule-Out | 87.18% | 82.91% | 88.03% | 83.76% | +0.85% | +0.85% |
| Balanced Accuracy (POS + NEG) | 82.98% | 86.91% | 78.11% | 79.00% | -4.87% | -7.91% |
| Binary Macro-F1 (POS + NEG) | 81.36% | 87.04% | 75.30% | 77.23% | -6.06% | -9.81% |
| POSITIVE F1-Score | 84.55% | 90.45% | 77.81% | 80.77% | -6.74% | -9.68% |
| NEGATIVE F1-Score | 78.16% | 83.62% | 72.79% | 73.68% | -5.37% | -9.94% |
| Clinical Adjudication Success Rate | 81.90% | 87.94% | 75.56% | 77.78% | -6.34% | -10.16% |

## 2. Semantic, Lexical & Protocol Metrics (Tracks 2 & 3)

| Metric | Base (No RAG) | SFT (No RAG) | Base + LightRAG | SFT + LightRAG | Δ(SFT+RAG − SFT) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| BERTScore Recall (Length-Fair) | 0.8302 | 0.8579 | 0.8250 | 0.8490 | -0.0089 |
| BERTScore F1 | 0.8262 | 0.8649 | 0.8273 | 0.8583 | -0.0066 |
| BERTScore Precision | 0.8227 | 0.8726 | 0.8299 | 0.8683 | -0.0043 |
| Semantic Presentation Grounding | 0.5246 | 0.4129 | 0.5112 | 0.4001 | -0.0128 |
| ROUGE-L Recall (Length-Fair) | 0.1932 | 0.2406 | 0.1743 | 0.2087 | -0.0319 |
| ROUGE-L F1 | 0.1114 | 0.2569 | 0.1187 | 0.2288 | -0.0281 |
| 3-Part Format Compliance | 99.68% | 100.00% | 100.00% | 100.00% | +0.00% |
| Target Disease Header Match | 42.22% | 73.97% | 39.68% | 58.41% | -15.56% |
| Joint 3-Part Format + Label | 81.59% | 87.94% | 75.56% | 77.78% | -10.16% |

## 3. LightRAG Retrieval Summary

| Recall@1 | Recall@3 | Recall@5 | MRR@1 | MRR@3 | MRR@5 | Avg Context Chars | Non-Empty Rate |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.4444 | 0.6190 | 0.7175 | 0.4444 | 0.5217 | 0.5439 | 4336.0 | 100.00% |

## 4. Per-Disease Label Accuracy Breakdown

| Disease | N (P/N) | Base (No RAG) | SFT (No RAG) | Base + LightRAG | SFT + LightRAG | Best |
| :--- | :---: | ---: | ---: | ---: | ---: | :--- |
| Aspergillosis | 22 (13/9) | 100.00% | 100.00% | 95.45% | 95.45% | **Base / SFT** |
| Brucellosis | 24 (14/10) | 75.00% | 83.33% | 70.83% | 58.33% | **SFT** |
| COVID-19 | 20 (13/7) | 65.00% | 70.00% | 50.00% | 70.00% | **SFT / SFT+RAG** |
| Cryptococcosis | 20 (14/6) | 90.00% | 100.00% | 95.00% | 95.00% | **SFT** |
| Cytomegalovirus | 21 (11/10) | 85.71% | 95.24% | 85.71% | 85.71% | **SFT** |
| Dengue | 20 (12/8) | 45.00% | 75.00% | 60.00% | 50.00% | **SFT** |
| Echinococcosis | 22 (14/8) | 90.91% | 95.45% | 86.36% | 86.36% | **SFT** |
| HIV_AIDS | 13 (7/6) | 76.92% | 69.23% | 69.23% | 76.92% | **Base / SFT+RAG** |
| Histoplasmosis | 14 (9/5) | 92.86% | 92.86% | 85.71% | 85.71% | **Base / SFT** |
| Leishmaniasis | 24 (14/10) | 100.00% | 95.83% | 95.83% | 95.83% | **Base** |
| Leprosy | 8 (5/3) | 75.00% | 87.50% | 62.50% | 25.00% | **SFT** |
| Malaria | 20 (13/7) | 80.00% | 70.00% | 65.00% | 65.00% | **Base** |
| Neurocysticercosis | 9 (6/3) | 88.89% | 88.89% | 88.89% | 100.00% | **SFT+RAG** |
| Nocardiosis | 10 (7/3) | 90.00% | 80.00% | 40.00% | 40.00% | **Base** |
| Pneumocystis | 20 (12/8) | 95.00% | 100.00% | 75.00% | 100.00% | **SFT / SFT+RAG** |
| Syphilis | 21 (14/7) | 71.43% | 100.00% | 57.14% | 80.95% | **SFT** |
| Tuberculosis | 27 (20/7) | 74.07% | 81.48% | 77.78% | 74.07% | **SFT** |
