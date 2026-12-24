# `finetune/` Directory Guide

This document describes the purpose, responsibilities, and key entry points of every file in [`finetune/`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/) and its [`finetune/dataset/`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/dataset/) subdirectory.

---

## 1. Core Pipeline Scripts

### [`dataset_loader.py`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/dataset_loader.py)
**Role:** Dataset ingestion, clinical presentation formatting, prompt construction, and ground-truth standardization.
- **Default Paths:** Points to `finetune/dataset/train_sft.jsonl`, `finetune/dataset/test_benchmark.jsonl`, and `finetune/dataset/split_summary.json`.
- **Input Formatting (`format_soap_presentation`):** Concatenates non-empty `subjective` (`chief_complaint`, `history_of_present_illness`, `past_medical_history`, `review_of_systems`) and `objective` (`physical_examination`, `routine_investigations`, `advanced_workup`) fields into clean clinical prose without SOAP section headers or field prefixes.
- **Ground Truth Formatting (`load_soap_record`, `format_target_output`):** Combines `clinical_label`, `target_disease`, and `assessment_and_confirmation` into the standardized 3-part completion:
  - `Clinical Label: <POSITIVE or NEGATIVE>`
  - `Target Disease: <target_disease>`
  - `Assessment & Confirmation: <assessment_and_confirmation>`
- **Prompting & Dataset Export (`format_positive_diseases_prompt`, `load_dataset_from_path`):** Builds `chatml` or `alpaca` datasets with `include_candidate_hint=True` by default (candidate verification for `POSITIVE`/`NEGATIVE` pairs) or `include_candidate_hint=False` (open-ended diagnosis), and supports `--label_filter` (`all`, `POSITIVE`, `NEGATIVE`).
- **CLI Preview:** Can be run standalone (`python3 finetune/dataset_loader.py --limit 2`) to inspect formatted system/user/assistant messages.

### [`train_qlora.py`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/train_qlora.py)
**Role:** Supervised Fine-Tuning (SFT) script using 4-bit NF4 QLoRA and TRL's `SFTTrainer`.
- **Training Data:** Defaults to `finetune/dataset/train_sft.jsonl` with `--max_seq_length 1536`, `--label_filter`, and `--no_candidate_hint`.
- **Loss Masking:** Uses `DataCollatorForCompletionOnlyLM` (with a built-in fallback for newer TRL versions) so Cross-Entropy loss is computed only on the assistant's 3-part completion tokens.
- **Model & Adapter Output:** Quantizes the base model (default `meta-llama/Meta-Llama-3-8B-Instruct`) with `BitsAndBytesConfig` (4-bit NF4, double quantization), attaches LoRA adapters (`r=16`, `lora_alpha=32`, `lora_dropout=0.05`) across attention and MLP projections, and saves the final adapter and tokenizer to `<output_dir>/final_adapter`.
- **Dry-Run Mode:** Supports `--dry_run` to validate dataset formatting and prompt structure without loading a GPU model.

### [`inference_qlora.py`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/inference_qlora.py)
**Role:** Single-case inference and prompt-preview script for the fine-tuned QLoRA adapter.
- **Inputs:** Accepts a dataset sample by index (`--sample_index` against `--dataset_path`, defaulting to `finetune/dataset/test_benchmark.jsonl`), a single JSON case file (`--case_file`), raw text (`--findings`), or a built-in fallback clinical prose example.
- **Execution:** Loads the 4-bit base model and `PeftModel` adapter via `run_inference()` and prints the generated 3-part response alongside the ground-truth `clinical_label`, `target_disease`, and reference completion.
- **Dry-Run Mode:** Supports `--dry_run` to preview the exact formatted prompt and ground truth without loading model weights.

### [`evaluate_model.py`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/evaluate_model.py)
**Role:** Label-aware and semantic evaluation suite comparing the Base Model vs. Fine-Tuned QLoRA Model on `finetune/dataset/test_benchmark.jsonl`.
- **17-Disease Catalog (`DISEASE_ALIASES`, `normalize_disease_name`):** Covers all 17 train/test diseases and normalizes space/hyphen/underscore variants and medical synonyms.
- **Label-Aware Diagnostics (`parse_structured_3part_output`, `adjudicate_target_label`, `evaluate_open_differential_diagnosis`):** Parses the 3-part output with clause-level negation fallback to compute `POSITIVE` Sensitivity/Recall, `NEGATIVE` Specificity/Rule-Out Accuracy, Balanced Accuracy, Binary Macro-F1, and multi-disease hallucination counts.
- **Semantic & Lexical Metrics:**
  - **BERTScore (`compute_bert_score_detailed`):** Primary semantic similarity between predicted and reference `Assessment & Confirmation` prose (BiomedBERT with `roberta-large` and offline contextual subword fallbacks).
  - **Presentation Grounding (`compute_presentation_grounding`):** Semantic grounding against the concatenated clinical presentation.
  - **Optional 4-Criteria Scoring (`score_four_clinical_criteria`):** Supports `--use_llm_judge` or `--embedding_model` to score primary diagnosis/rule-out, confirmatory evidence, differential accuracy, and management plan consistency.
  - **Lexical Overlap (`compute_rouge_scores`, `compute_bleu_scores`):** Reports `ROUGE-L Recall` alongside `ROUGE-L F1`, `ROUGE-1`, `ROUGE-2`, and `BLEU`.
- **Modes & Artifacts:** Supports `--eval_mode` (`compare`, `finetuned`, `base`) and `--dry_run`, saving summaries and case-level breakdowns (`comparison_summary.json`, `comparison_cases.jsonl`, `clinical_wins.jsonl`, `clinical_regressions.jsonl`) to `--output_dir`.

### [`export_qlora_output.py`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/export_qlora_output.py)
**Role:** Packaging and distribution utility for trained QLoRA artifacts.
- **Archiving (`package_qlora_artifacts`):** Bundles the saved LoRA adapter (`final_adapter`) and evaluation outputs (`eval_results`, summary JSONs, charts) into a timestamped `.zip` archive.
- **Export Targets:** Supports browser download in Google Colab (`--download`), backup to Google Drive (`--save_drive`), and uploading the adapter folder to Hugging Face Hub (`--push_hub`).

---

## 2. Testing & Interactive Notebook

### [`test_qlora_pipeline.py`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/test_qlora_pipeline.py)
**Role:** `unittest` verification suite for the end-to-end data, training-math, and evaluation pipeline.
- Verifies headerless `format_soap_presentation()` output and claim extraction.
- Validates `include_candidate_hint=True/False` prompting, ChatML/Alpaca loading, `NEGATIVE` record handling, `--label_filter`, and unpopulated template filtering.
- Checks completion-only Cross-Entropy loss masking (`-100` gradients) when PyTorch is installed.
- Verifies `split_summary.json` (`total_records == 2507`, `patient_leakage_across_splits == 0`), `train_sft.jsonl` (1,756 records), `test_benchmark.jsonl` (315 records), all 17 diseases, and exact schema keys.
- Tests `evaluate_model.py` across all 17 diseases, `POSITIVE`/`NEGATIVE` adjudication, `ROUGE-L Recall`, and offline BERTScore/4-criteria fallbacks.

### [`clinical_qlora_and_evaluation.ipynb`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/clinical_qlora_and_evaluation.ipynb)
**Role:** Self-contained Google Colab / Jupyter notebook mirroring the full QLoRA workflow.
- Covers dependency installation, Hugging Face authentication, pre-split dataset ingestion (`train_sft.jsonl` and `test_benchmark.jsonl`), 4-bit NF4 model loading, `SFTTrainer` training (`MAX_SEQ_LEN = 1536`), interactive single-case inference, Base vs. Fine-Tuned comparative evaluation, 3-pillar matplotlib visualizations, and artifact export.

---

## 3. Dataset Directory ([`finetune/dataset/`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/dataset/))

All JSONL records share the 8-key schema: `case_id`, `pair_id`, `target_disease`, `clinical_label` (`POSITIVE` or `NEGATIVE`), `quality_ranking_score`, `raw_case_text`, `soap_note`, and `split`.

| File | Purpose | Key Contents |
| :--- | :--- | :--- |
| [`train_sft.jsonl`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/dataset/train_sft.jsonl) | Fine-tuning training split | 1,756 records (1,606 unique `case_id`s; 1,135 `POSITIVE` / 621 `NEGATIVE`) across 17 diseases |
| [`test_benchmark.jsonl`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/dataset/test_benchmark.jsonl) | Held-out evaluation split | 315 records (283 unique `case_id`s; 198 `POSITIVE` / 117 `NEGATIVE`) across 17 diseases |
| [`rag_knowledge_base.jsonl`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/dataset/rag_knowledge_base.jsonl) | Retrieval knowledge base split (excluded from SFT/eval) | 436 records (394 unique `case_id`s; 277 `POSITIVE` / 159 `NEGATIVE`) across 21 diseases |
| [`split_summary.json`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/dataset/split_summary.json) | Split audit & per-disease counts | Confirms `total_records: 2507`, `total_unique_case_ids: 2283`, and `patient_leakage_across_splits: 0` |

---

## 4. Environment & System Files

- **[`.env`](file:///Users/quanninh/Documents/Fourth_year/Project/HealthCareAgent/finetune/.env):** Local environment configuration file for scripts run from `finetune/`.
- **`.DS_Store`:** macOS Finder directory metadata file (not used by the pipeline).
