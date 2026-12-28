# Step-by-Step Running Commands Guide

This operational manual documents the commands to set up the environment, authenticate with Hugging Face, validate datasets, run **Supervised Fine-Tuning (SFT) using QLoRA** on the pre-split `POSITIVE` / `NEGATIVE` clinical dataset, and run inference and comparative evaluation.

All commands below assume you are running from the **repository root** (`HealthCareAgent/`).

---

## Quick Reference Table of Commands

| Step | Action | Command |
| :--- | :--- | :--- |
| **1** | Environment Setup | `python3 -m venv venv && source venv/bin/activate` |
| **2** | Install Dependencies | `pip install -r finetune/requirements.txt` |
| **3** | Hugging Face Auth | Put `HF_TOKEN=hf_...` in `finetune/.env` (or `export HF_TOKEN=...` / `huggingface-cli login`) |
| **4** | Pre-Flight Unit Tests | `python3 test/test_qlora_pipeline.py` |
| **5** | Dataset Format Check | `python3 finetune/train_qlora.py --dry_run --dataset_path dataset/train_sft.jsonl --max_samples 1` |
| **6A** | **Full SFT QLoRA Training** | `python3 finetune/train_qlora.py --dataset_path dataset/train_sft.jsonl --epochs 2 --output_dir ./qlora_sft_output` |
| **6B** | **Fast Smoke Test (10 cases)** | `python3 finetune/train_qlora.py --dataset_path dataset/train_sft.jsonl --max_samples 10 --epochs 1 --output_dir ./qlora_smoke_test` |
| **7** | Inference on Dataset Case | `python3 finetune/inference_qlora.py --dataset_path dataset/test_benchmark.jsonl --sample_index 0` |
| **8** | Custom Clinical Evaluation | `python3 finetune/inference_qlora.py --disease "COVID-19" --findings "..."` |
| **9** | **Base vs Fine-Tuned Comparison** | `python3 finetune/evaluate_model.py --eval_mode compare --dataset_path dataset/test_benchmark.jsonl` |

---

## Phase 1: Environment Setup & Prerequisites

### 1.1 Hardware Sizing Recommendations
* **Supervised Fine-Tuning using QLoRA (Base 8B in 4-bit NF4 + LoRA Adapters):**
  * Memory footprint: **~8–12 GB VRAM**.
  * Fits on standard GPUs: RTX 3080/3090/4080/4090, T4, A10G, V100, A5000, A100.
  * No 70B online teacher is needed in memory because the dataset already contains offline-distilled `assessment_and_confirmation` targets.

### 1.2 Virtual Environment Creation & Installation
```bash
# 1. Create a dedicated Python virtual environment
python3 -m venv venv

# 2. Activate virtual environment
source venv/bin/activate

# 3. Upgrade pip and wheel
pip install --upgrade pip setuptools wheel

# 4. Install all required dependencies
pip install -r finetune/requirements.txt
```

### 1.3 Hugging Face Authentication (For `meta-llama/Meta-Llama-3-8B-Instruct`)
`meta-llama/Meta-Llama-3-8B-Instruct` is a gated model. Accept Meta's license agreement on Hugging Face, then provide your token using **any** of these methods:

1. **Local `.env` file (recommended for local runs):**
   Add your token to `finetune/.env` (or `.env` at the repo root):
   ```env
   HF_TOKEN=hf_your_actual_token_here
   ```
   `train_qlora.py`, `evaluate_model.py`, and `inference_qlora.py` automatically load `HF_TOKEN` from `finetune/.env` via `load_hf_token()` (and `clinical_qlora_and_evaluation.ipynb` checks `os.environ`, Colab secrets, and `.env`).
2. **Environment variable:**
   ```bash
   export HF_TOKEN=hf_your_actual_token_here
   ```
3. **Hugging Face CLI cache:**
   ```bash
   huggingface-cli login
   ```

> **Note:** The default BERTScore encoder (`microsoft/BiomedNLP-BiomedBERT-base-uncased-abstract-fulltext`) and its fallback (`roberta-large`) are public models and do not require `HF_TOKEN`.

---

## Phase 2: Pre-Flight Pipeline & Dataset Validation

Always run dry-run validation before committing GPU compute hours.

### 2.1 Run Unit Tests
Verifies prompt formatting (`include_candidate_hint=True/False`), ChatML/Alpaca loading, `NEGATIVE` record handling, `--label_filter`, metric calculations, and completion loss masking:
```bash
python3 test/test_qlora_pipeline.py
```

### 2.2 Dry-Run Dataset & Prompt Inspection (ChatML Format)
Inspects how clinical presentations are formatted (default Candidate Verification mode) without downloading models:
```bash
python3 finetune/train_qlora.py \
    --dry_run \
    --dataset_path dataset/train_sft.jsonl \
    --max_samples 1
```

### 2.3 Dry-Run Dataset Inspection (Alpaca & Open-Ended Modes)
```bash
# Alpaca format
python3 finetune/train_qlora.py \
    --dry_run \
    --dataset_path dataset/train_sft.jsonl \
    --format_type alpaca \
    --max_samples 1

# Open-ended diagnosis mode (omits Candidate Target Disease hint)
python3 finetune/train_qlora.py \
    --dry_run \
    --dataset_path dataset/train_sft.jsonl \
    --no_candidate_hint \
    --max_samples 1
```

### 2.4 Verify Inference Prompt Construction
Inspects how a benchmark test case is presented to the model:
```bash
python3 finetune/inference_qlora.py \
    --dry_run \
    --dataset_path dataset/test_benchmark.jsonl \
    --sample_index 0
```

---

## Phase 3: Training Execution Commands

### Scenario A: Full Supervised Fine-Tuning (QLoRA)
Trains `meta-llama/Meta-Llama-3-8B-Instruct` on the pre-split training set (`dataset/train_sft.jsonl`, 1,756 `POSITIVE`/`NEGATIVE` records across 17 diseases):

```bash
python3 finetune/train_qlora.py \
    --model_name_or_path meta-llama/Meta-Llama-3-8B-Instruct \
    --dataset_path dataset/train_sft.jsonl \
    --format_type chatml \
    --max_seq_length 1536 \
    --batch_size 2 \
    --gradient_accumulation_steps 8 \
    --learning_rate 2e-4 \
    --epochs 2 \
    --lora_r 16 \
    --lora_alpha 32 \
    --lora_dropout 0.05 \
    --output_dir ./qlora_sft_output
```

Optional training flags:
* `--no_candidate_hint`: Train in open-ended diagnosis mode (`"Which diseases is the patient positive?"`) instead of candidate verification.
* `--label_filter {all,POSITIVE,NEGATIVE}`: Filter training records by `clinical_label` for ablation runs.

### Scenario B: Fast Debugging / Smoke Run (10 Samples)
Before launching a full run, verify the training loop, completion loss masking, backward pass, and adapter saving end-to-end:

```bash
python3 finetune/train_qlora.py \
    --dataset_path dataset/train_sft.jsonl \
    --max_samples 10 \
    --epochs 1 \
    --output_dir ./qlora_smoke_test
```

### Scenario C: Background Execution via `tmux` or `nohup`
For long-running training jobs on remote compute instances:

#### Using `tmux`:
```bash
tmux new -s train_sft
source venv/bin/activate
python3 finetune/train_qlora.py \
    --dataset_path dataset/train_sft.jsonl \
    --epochs 2 \
    --output_dir ./qlora_sft_output
# Detach: Ctrl+B, then D
# Re-attach: tmux attach -t train_sft
```

#### Using `nohup`:
```bash
nohup python3 finetune/train_qlora.py \
    --dataset_path dataset/train_sft.jsonl \
    --epochs 2 \
    --output_dir ./qlora_sft_output \
    > training.log 2>&1 &

tail -f training.log
```

---

## Phase 4: Post-Training Inference & Evaluation

Once training finishes, the final LoRA adapter is saved at `./qlora_sft_output/final_adapter`.

### 4.1 Evaluate Cases from the Benchmark Dataset
```bash
# Evaluate a specific sample from test_benchmark.jsonl
python3 finetune/inference_qlora.py \
    --adapter_path ./qlora_sft_output/final_adapter \
    --base_model meta-llama/Meta-Llama-3-8B-Instruct \
    --dataset_path dataset/test_benchmark.jsonl \
    --sample_index 0
```

### 4.2 Evaluate Custom Unseen Patient Findings
Provide concatenated clinical presentation prose directly from the command line:

```bash
python3 finetune/inference_qlora.py \
    --adapter_path ./qlora_sft_output/final_adapter \
    --disease "COVID-19" \
    --findings "A 45-year-old patient presented with acute onset fever, dyspnea, and bilateral ground-glass lung infiltrates on CT. Real-time RT-PCR nasopharyngeal swab tested positive for SARS-CoV-2 RNA." \
    --temperature 0.1
```

```bash
python3 finetune/inference_qlora.py \
    --adapter_path ./qlora_sft_output/final_adapter \
    --disease "Tuberculosis" \
    --findings "A patient presented with a chronic productive cough for 4 weeks accompanied by night sweats and weight loss. Sputum smear microscopy identified acid-fast bacilli (AFB 3+), and GeneXpert MTB/RIF detected Mycobacterium tuberculosis without rifampicin resistance." \
    --temperature 0.1
```

### 4.3 Head-to-Head Evaluation: Base Model vs Fine-Tuned Model
Runs the 3-pillar evaluation suite on the held-out benchmark split (`dataset/test_benchmark.jsonl`):
* **Pillar 1 (Label-Aware Diagnostic Adjudication):** `POSITIVE` Sensitivity/Recall, `NEGATIVE` Specificity (Rule-Out Accuracy), Balanced Accuracy, and Binary Macro-F1 across 17 diseases.
* **Pillar 2 (Primary Semantic Similarity):** BERTScore Precision, Recall, and F1 (default `microsoft/BiomedNLP-BiomedBERT-base-uncased-abstract-fulltext`, fallback `roberta-large` / offline heuristic), plus optional `--use_llm_judge` / `--embedding_model`.
* **Pillar 3 (Length-Fair Lexical Overlap):** ROUGE-L Recall, ROUGE-L F1, ROUGE-1/2, and BLEU.
* Exports `comparison_summary.json`, `comparison_cases.jsonl`, and `clinical_wins.jsonl` to `--output_dir`.

```bash
# 1. Full comparative evaluation on held-out benchmark test cases
python3 finetune/evaluate_model.py \
    --eval_mode compare \
    --base_model meta-llama/Meta-Llama-3-8B-Instruct \
    --adapter_path ./qlora_sft_output/final_adapter \
    --dataset_path dataset/test_benchmark.jsonl \
    --output_dir ./eval_results

# 2. Fast comparative dry-run (validates metrics & report formatting without GPU)
python3 finetune/evaluate_model.py \
    --dry_run \
    --dataset_path dataset/test_benchmark.jsonl \
    --max_samples 10

# 3. Fine-Tuned model only (standalone)
python3 finetune/evaluate_model.py \
    --eval_mode finetuned \
    --adapter_path ./qlora_sft_output/final_adapter \
    --dataset_path dataset/test_benchmark.jsonl

# 4. Base model only (standalone zero-shot baseline)
python3 finetune/evaluate_model.py \
    --eval_mode base \
    --base_model meta-llama/Meta-Llama-3-8B-Instruct \
    --dataset_path dataset/test_benchmark.jsonl
```

---

## Phase 5: Hyperparameter Tuning Reference (`train_qlora.py`)

| Flag | Default | Description | Guidance |
| :--- | :--- | :--- | :--- |
| `--batch_size` | `2` | Per-device training batch size | Lower to `1` if you hit GPU VRAM limits. |
| `--gradient_accumulation_steps` | `8` | Steps before gradient update | Effective batch size = `batch_size * gradient_accumulation_steps` (`16` by default). |
| `--learning_rate` | `2e-4` | LoRA AdamW learning rate | Recommended range for QLoRA SFT: `1e-4` to `3e-4`. |
| `--epochs` | `2` | Number of training epochs | Increase to `3` if loss has not converged. |
| `--lora_r` | `16` | LoRA rank dimension | Higher rank (`32` or `64`) provides greater capacity for complex reasoning. |
| `--lora_alpha` | `32` | LoRA scaling factor | Typically set to $2 \times r$. |
| `--lora_dropout` | `0.05` | LoRA dropout rate | Prevents overfitting on reasoning patterns. |
| `--max_seq_length` | `1536` | Maximum token sequence length | Covers `train_sft.jsonl` notes + 3-part ground truth without truncation. |
| `--warmup_ratio` | `0.03` | Linear warmup ratio | Smoothly ramps learning rate during initial training steps. |
| `--lr_scheduler_type` | `cosine` | Learning rate schedule | Cosine schedule provides gradual decay toward end of training. |

---

## Phase 6: Post-SFT On-Policy DPO (`RLHF/train_dpo.py`)

For full DPO data generation and LLM-as-a-Judge steps, see `RLHF/RUNNING_DPO.md`.

### 6.1 Prepare Length-Matched & Class-Balanced Split
```bash
python3 RLHF/prepare_dpo_dataset.py \
  --input_file dataset/dpo_dataset/raw_dpo_onpolicy.jsonl \
  --train_output dataset/dpo_dataset/train_dpo_onpolicy.jsonl \
  --val_output dataset/dpo_dataset/val_dpo_onpolicy.jsonl \
  --summary_output dataset/dpo_dataset/dpo_logs/dpo_onpolicy_split_summary.json \
  --min_length_ratio 0.85 \
  --max_length_ratio 1.15 \
  --max_positive_ratio 1.0
```

### 6.2 Train Post-SFT On-Policy DPO (Default Hyperparameters)
```bash
python3 RLHF/train_dpo.py \
  --base_model meta-llama/Llama-3.1-8B-Instruct \
  --sft_adapter_path checkpoints/final_adapter \
  --train_file dataset/dpo_dataset/train_dpo_onpolicy.jsonl \
  --val_file dataset/dpo_dataset/val_dpo_onpolicy.jsonl \
  --output_dir checkpoints/dpo_onpolicy_8b_sft \
  --beta 0.2 \
  --rpo_alpha 0.1 \
  --learning_rate 5e-6 \
  --num_train_epochs 1.0 \
  --per_device_train_batch_size 2 \
  --gradient_accumulation_steps 8 \
  --no_candidate_hint
```

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--beta` | `0.2` | KL constraint strength keeping DPO close to SFT reference. |
| `--rpo_alpha` | `0.1` | Light NLL anchor on `chosen` to prevent likelihood displacement without over-shifting class prior. |
| `--learning_rate` | `5e-6` | Conservative post-SFT learning rate for QLoRA DPO. |
| `--num_train_epochs` | `1.0` | Training epochs. |
| `--per_device_train_batch_size` | `2` | Per-device batch size (`grad_accum=8` → effective batch size `16`). |

---

## Phase 7: Troubleshooting & Common Pitfalls

1. **CUDA Out of Memory (OOM):**
   * Lower `--batch_size 1` and increase `--gradient_accumulation_steps 16` or `32`.
   * Ensure 4-bit NF4 quantization is enabled (default in `train_qlora.py`).
2. **Gated Model Access / 401 or 403 Forbidden:**
   * Accept the license terms at [meta-llama/Meta-Llama-3-8B-Instruct](https://huggingface.co/meta-llama/Meta-Llama-3-8B-Instruct).
   * Verify `HF_TOKEN=hf_...` is set in `finetune/.env` (or exported in your shell / via `huggingface-cli login`).
3. **`bitsandbytes` CUDA Architecture Warning:**
   * Ensure `pip install -U bitsandbytes>=0.43.0` is installed with a CUDA-compatible PyTorch build.
4. **Dataset Path Not Found (`finetune/dataset/...` vs `dataset/...`):**
   * If your split files live in `dataset/train_sft.jsonl` and `dataset/test_benchmark.jsonl` at the repo root, pass `--dataset_path dataset/train_sft.jsonl` (for training) and `--dataset_path dataset/test_benchmark.jsonl` (for inference/evaluation).
