# Running Commands Guide — End-to-End RAFT → DPO Pipeline (`raft/` + `RLHF/`)

This operational guide documents the Slurm and direct CLI commands to validate, build the **RAFT (Retrieval-Augmented Fine-Tuning)** training dataset, train the QLoRA RAFT adapter on `meta-llama/Llama-3.1-8B-Instruct`, run the 3-condition Phase 4 ablation evaluation on `dataset/test_benchmark.jsonl` (315 cases), and continue into **Post-RAFT DPO** alignment and re-evaluation.

All commands below assume you are running from the **repository root** (`HealthCareAgent/`).

> **Scope Boundary:** `lightrag_rag_kb_wd/` and `hybrid_eval/lightrag_retriever.py` are treated as **read-only black boxes** and are never modified by these scripts.

---

## Quick Reference Table of Commands

| Step | Action | Command |
| :--- | :--- | :--- |
| **0** | Pre-Flight Unit Tests | `python3 -m unittest test/test_raft_pipeline.py -v` |
| **0** | End-to-End Dry Run (CPU-safe) | `python3 raft/build_raft_dataset.py --dry_run --output_path /tmp/test_train_raft.jsonl --stats_path /tmp/test_raft_summary.json && python3 raft/train_raft_qlora.py --dataset_path /tmp/test_train_raft.jsonl --dry_run` |
| **1A** | **Build RAFT Dataset (Slurm, GPU)** | `sbatch raft/build_raft_dataset.slurm` |
| **1B** | Build RAFT Dataset (Pre-cached, CPU) | `python3 raft/build_raft_dataset.py --no_candidate_hint --seed 42` |
| **2A** | **Train QLoRA RAFT Adapter (Slurm)** | `sbatch raft/train_raft_qlora.slurm` |
| **2B** | Train with `max_seq_length=4096` (Slurm) | `sbatch raft/train_raft_qlora.slurm --max_seq_length 4096` |
| **2C** | Train QLoRA RAFT Adapter (Direct CLI) | `python3 raft/train_raft_qlora.py --dataset_path dataset/raft_dataset/train_raft.jsonl --final_adapter_dir checkpoints/raft_adapter` |
| **3A** | Generate Distractor-Only Test Cache | `python3 raft/build_distractor_eval_cache.py` |
| **3B** | **Run All 3 RAFT Ablation Evals (Slurm)** | `sbatch raft/eval_raft_ablation.slurm` |
| **4A** | Generate On-Policy RAFT Candidates (GPU) | `python3 RLHF/generate_sft_candidates.py --input_file dataset/train_sft.jsonl --output_file dataset/dpo_dataset/raft_onpolicy_candidates.jsonl --adapter_path checkpoints/raft_adapter --num_samples 4` |
| **4B** | Judge On-Policy RAFT Candidates (API) | `python3 RLHF/judge_onpolicy_dpo.py --input_file dataset/dpo_dataset/raft_onpolicy_candidates.jsonl --output_file dataset/dpo_dataset/raw_dpo_onpolicy_raft.jsonl --model openai/gpt-4.1-mini --confirm_swapped` |
| **4C** | Filter & Split RAFT DPO Dataset (CPU) | `python3 RLHF/prepare_dpo_dataset.py --input_file dataset/dpo_dataset/raw_dpo_onpolicy_raft.jsonl --train_output dataset/dpo_dataset/train_dpo_onpolicy_raft.jsonl --val_output dataset/dpo_dataset/val_dpo_onpolicy_raft.jsonl --summary_output dataset/dpo_dataset/dpo_logs/dpo_onpolicy_raft_split_summary.json --min_length_ratio 0.85 --max_length_ratio 1.15 --max_positive_ratio 1.0` |
| **4D** | **Train Post-RAFT DPO Adapter (GPU)** | `python3 RLHF/train_dpo.py --base_model meta-llama/Llama-3.1-8B-Instruct --sft_adapter_path checkpoints/raft_adapter --train_file dataset/dpo_dataset/train_dpo_onpolicy_raft.jsonl --val_file dataset/dpo_dataset/val_dpo_onpolicy_raft.jsonl --output_dir checkpoints/dpo_onpolicy_raft_8b --no_candidate_hint` |
| **4E** | **Run 3-Way Ablation Eval on RAFT+DPO (Slurm)** | `sbatch --export=ALL,ADAPTER_PATH=/home/koikk/Project/HealthCareAgent/checkpoints/dpo_onpolicy_raft_8b/final_dpo_adapter raft/eval_raft_ablation.slurm` |

---

## 0. Prerequisites & Environment

1. **Install Python dependencies:**
   ```bash
   pip install -r requirements.txt
   ```
2. **Configure Hugging Face authentication** (`meta-llama/Llama-3.1-8B-Instruct` is gated):
   - Add `HF_TOKEN=hf_your_actual_token_here` to `.env` (or `finetune/.env`), **or**
   - Export it in your shell:
     ```bash
     export HF_TOKEN=hf_your_actual_token_here
     ```
3. **Slurm cluster defaults** (configured in `raft/*.slurm`):
   - Working directory: `/home/koikk/Project/HealthCareAgent`
   - Python binary: `/home/koikk/.venv/bin/python`
   - Hugging Face cache & temp dirs: `/data/koikk/huggingface`, `/data/koikk/tmp`
   - Hardware request: `--gres=gpu:a100:1`, `--cpus-per-task=12`, `--mem=48G`, `--time=24:00:00`
   - `HF_TOKEN` is read automatically from `.env` if not already exported.

---

## 1. Pre-Flight Checks (CPU-Safe / No GPU)

Run these before submitting GPU jobs.

### 1.1 Unit Tests
```bash
# RAFT pipeline tests only (prompt alignment, zero-leakage, 60/25/15 buckets, distractor cache, trainer defaults)
python3 -m unittest test/test_raft_pipeline.py -v

# Full repository unit test suite (27 tests)
python3 -m unittest discover -s test -p "test_*.py"
```

### 1.2 End-to-End Dry Run (Uses `/tmp/` — Leaves Real Dataset Paths Clean)
Verifies zero-leakage assertions, 60/25/15 bucket proportions, 3-part completion formatting, and prompt placement without loading the LLM or creating `dataset/raft_dataset/train_raft.jsonl`:
```bash
python3 raft/build_raft_dataset.py \
    --dry_run \
    --output_path /tmp/test_train_raft.jsonl \
    --stats_path /tmp/test_raft_summary.json

python3 raft/train_raft_qlora.py \
    --dataset_path /tmp/test_train_raft.jsonl \
    --dry_run

rm -f /tmp/test_train_raft.jsonl /tmp/test_raft_summary.json
```

### 1.3 Slurm Script Syntax Check
```bash
bash -n raft/build_raft_dataset.slurm raft/train_raft_qlora.slurm raft/eval_raft_ablation.slurm
```

---

## 2. Step 1 — Build RAFT Training Dataset (60 / 25 / 15)

Builds `dataset/raft_dataset/train_raft.jsonl` using **100% of `dataset/train_sft.jsonl`** (1,756 records, stratified by `target_disease × clinical_label`):
- **Bucket A (60%, ~1,054):** Real LightRAG hit (detected via content-based `check_disease_match(retrieved_context, target_disease)` rather than `ir_metrics["recall@5"]`), or a real miss injected with 1 concise random same-disease reference case from `dataset/rag_knowledge_base.jsonl` formatted neutrally as a LightRAG-native Relationship JSON entry at a randomized position (no `[Oracle ...]` tag).
- **Bucket B (25%, ~439):** Real LightRAG miss (verified not to mention `target_disease`), or a swapped wrong-disease cached LightRAG context filtered for zero target-disease text leaks (prioritizing high-confusion pairs).
- **Bucket C (15%, ~263):** Empty context (standard No-RAG prompt to prevent catastrophic forgetting).
- Enforces zero patient leakage: `len(train_case_ids & test_case_ids) == 0` and `len(train_case_ids & kb_case_ids) == 0` (handles both `case_id` and KB `document_id`).

### 2.1 Slurm (Recommended on Cluster)
Collects any missing LightRAG contexts for `dataset/train_sft.jsonl` into `dataset/raft_dataset/train_sft_lightrag_contexts.jsonl` (resumable by `pair_id`), computes exact `meta-llama/Llama-3.1-8B-Instruct` token-length percentiles, and saves `train_raft.jsonl` + `raft_dataset_summary.json`:
```bash
sbatch raft/build_raft_dataset.slurm
```

### 2.2 Direct CLI — Collect Contexts on GPU + Build
```bash
python3 raft/build_raft_dataset.py \
    --train_path dataset/train_sft.jsonl \
    --kb_path dataset/rag_knowledge_base.jsonl \
    --test_path dataset/test_benchmark.jsonl \
    --contexts_path dataset/raft_dataset/train_sft_lightrag_contexts.jsonl \
    --output_path dataset/raft_dataset/train_raft.jsonl \
    --stats_path dataset/raft_dataset/raft_dataset_summary.json \
    --collect_contexts \
    --base_model meta-llama/Llama-3.1-8B-Instruct \
    --lightrag_working_dir lightrag_rag_kb_wd \
    --lightrag_mode mix \
    --lightrag_top_k 10 \
    --lightrag_chunk_top_k 5 \
    --lightrag_max_entity_tokens 600 \
    --lightrag_max_relation_tokens 600 \
    --lightrag_max_total_tokens 1500 \
    --lightrag_embedding_model sentence-transformers/all-MiniLM-L6-v2 \
    --tokenizer_model meta-llama/Llama-3.1-8B-Instruct \
    --no_candidate_hint \
    --seed 42
```

### 2.3 Direct CLI — Rebuild from Pre-Cached Contexts (CPU-Safe)
If `dataset/raft_dataset/train_sft_lightrag_contexts.jsonl` is already populated (e.g., exported by the LightRAG teammate or from a previous run), omit `--collect_contexts`:
```bash
python3 raft/build_raft_dataset.py \
    --train_path dataset/train_sft.jsonl \
    --kb_path dataset/rag_knowledge_base.jsonl \
    --test_path dataset/test_benchmark.jsonl \
    --contexts_path dataset/raft_dataset/train_sft_lightrag_contexts.jsonl \
    --output_path dataset/raft_dataset/train_raft.jsonl \
    --stats_path dataset/raft_dataset/raft_dataset_summary.json \
    --no_candidate_hint \
    --seed 42
```

> **Note:** Bucket proportions and oracle snippet length can be adjusted with `--bucket_a_ratio`, `--bucket_b_ratio`, `--bucket_c_ratio`, and `--oracle_max_chars` (defaults: `0.60`, `0.25`, `0.15`, `1200`).

---

## 3. Step 2 — Train QLoRA RAFT Adapter (`checkpoints/raft_adapter`)

Trains QLoRA directly from `meta-llama/Llama-3.1-8B-Instruct` with completion-only loss masking (`DataCollatorForCompletionOnlyLM` / fallback collator), dedicated non-EOS pad token (`<|finetune_right_pad_id|>` on Llama-3.1 so `<|eot_id|>` is never masked from loss), 4-bit NF4 + double quant (`bf16`), LoRA `r=16`, `alpha=32`, `dropout=0.05` on `q,k,v,o,gate,up,down_proj`, `lr=1e-4` (cosine, `warmup_ratio=0.05`), `epochs=2`, effective batch size `16` (`batch_size=2`, `gradient_accumulation_steps=8`), `max_seq_length=3072`, and `gradient_checkpointing=True`.

### 3.1 Slurm (Recommended on Cluster)
```bash
sbatch raft/train_raft_qlora.slurm
```

If pre-training token-length diagnostics warn that any assistant completion would be truncated at `3072`, re-run with `4096`:
```bash
sbatch raft/train_raft_qlora.slurm --max_seq_length 4096
```

### 3.2 Direct CLI — Full Training
```bash
python3 raft/train_raft_qlora.py \
    --model_name_or_path meta-llama/Llama-3.1-8B-Instruct \
    --dataset_path dataset/raft_dataset/train_raft.jsonl \
    --output_dir checkpoints/raft_qlora_runs \
    --final_adapter_dir checkpoints/raft_adapter \
    --max_seq_length 3072 \
    --batch_size 2 \
    --gradient_accumulation_steps 8 \
    --learning_rate 1e-4 \
    --epochs 2 \
    --warmup_ratio 0.05 \
    --lr_scheduler_type cosine \
    --lora_r 16 \
    --lora_alpha 32 \
    --lora_dropout 0.05 \
    --seed 42
```

### 3.3 Direct CLI — Fast GPU Smoke Test (16 samples, 1 epoch)
```bash
python3 raft/train_raft_qlora.py \
    --dataset_path dataset/raft_dataset/train_raft.jsonl \
    --max_samples 16 \
    --epochs 1 \
    --output_dir checkpoints/raft_smoke_runs \
    --final_adapter_dir checkpoints/raft_smoke_adapter
```

---

## 4. Step 3 — Evaluation & 3-Way Ablation Matrix (Phase 4)

Evaluates `checkpoints/raft_adapter` on `dataset/test_benchmark.jsonl` (315 cases, `--no_candidate_hint`) across all three conditions.

### 4.1 Run All 3 Conditions in One Slurm Job (Recommended)
```bash
sbatch raft/eval_raft_ablation.slurm
```

Override adapter or base model if needed:
```bash
ADAPTER_PATH=/home/koikk/Project/HealthCareAgent/checkpoints/raft_adapter \
    sbatch raft/eval_raft_ablation.slurm
```

### 4.2 Run Each Condition Individually

**Experiment 1 — `RAFT + LightRAG`** (reuses cached test contexts from `eval_results/lightrag_hybrid/retrieved_contexts.jsonl`):
```bash
# Slurm
sbatch eval_lightrag_hybrid.slurm \
    --eval_mode finetuned \
    --adapter_path /home/koikk/Project/HealthCareAgent/checkpoints/raft_adapter \
    --rag_cache_path /home/koikk/Project/HealthCareAgent/eval_results/lightrag_hybrid/retrieved_contexts.jsonl \
    --output_dir /home/koikk/Project/HealthCareAgent/eval_results/raft_lightrag \
    --report_dir /home/koikk/Project/HealthCareAgent/output/raft_lightrag

# Direct CLI
python3 hybrid_eval/evaluate_hybrid.py \
    --eval_mode finetuned \
    --use_lightrag \
    --rag_cache_path eval_results/lightrag_hybrid/retrieved_contexts.jsonl \
    --lightrag_working_dir lightrag_rag_kb_wd \
    --base_model meta-llama/Llama-3.1-8B-Instruct \
    --adapter_path checkpoints/raft_adapter \
    --dataset_path dataset/test_benchmark.jsonl \
    --no_candidate_hint \
    --output_dir eval_results/raft_lightrag \
    --report_dir output/raft_lightrag \
    --bertscore_model microsoft/BiomedNLP-BiomedBERT-base-uncased-abstract-fulltext \
    --max_new_tokens 512 \
    --temperature 0.0
```

**Experiment 2 — `RAFT (No RAG)`** (omit `--use_lightrag` to verify no catastrophic forgetting):
```bash
python3 hybrid_eval/evaluate_hybrid.py \
    --eval_mode finetuned \
    --base_model meta-llama/Llama-3.1-8B-Instruct \
    --adapter_path checkpoints/raft_adapter \
    --dataset_path dataset/test_benchmark.jsonl \
    --no_candidate_hint \
    --output_dir eval_results/raft_no_rag \
    --report_dir output/raft_no_rag \
    --bertscore_model microsoft/BiomedNLP-BiomedBERT-base-uncased-abstract-fulltext \
    --max_new_tokens 512 \
    --temperature 0.0
```

**Experiment 3 — `RAFT + Distractor-Only`** (stress-test wrong-disease distractor immunity):
```bash
# (Re)generate wrong-disease cache (315 cases, 0 same-disease violations, 0 target-disease text leaks)
python3 raft/build_distractor_eval_cache.py \
    --input_cache eval_results/lightrag_hybrid/retrieved_contexts.jsonl \
    --output_cache dataset/raft_dataset/test_distractor_only_contexts.jsonl \
    --seed 42

python3 hybrid_eval/evaluate_hybrid.py \
    --eval_mode finetuned \
    --use_lightrag \
    --rag_cache_path dataset/raft_dataset/test_distractor_only_contexts.jsonl \
    --lightrag_working_dir lightrag_rag_kb_wd \
    --base_model meta-llama/Llama-3.1-8B-Instruct \
    --adapter_path checkpoints/raft_adapter \
    --dataset_path dataset/test_benchmark.jsonl \
    --no_candidate_hint \
    --output_dir eval_results/raft_distractor_only \
    --report_dir output/raft_distractor_only \
    --bertscore_model microsoft/BiomedNLP-BiomedBERT-base-uncased-abstract-fulltext \
    --max_new_tokens 512 \
    --temperature 0.0
```

### 4.3 Target Success Criteria (Current Black-Box LightRAG)

| Metric | SFT (No RAG) | SFT + LightRAG (Before) | RAFT + LightRAG Target |
| :--- | :---: | :---: | :---: |
| **Binary Macro-F1** | 87.04% | 77.23% | **>= 87.0% – 89.0%** |
| **Balanced Accuracy** | 86.91% | 79.00% | **>= 87.0%** |
| **POSITIVE Sensitivity** | 90.91% | 74.24% | **>= 89.5%** |
| **NEGATIVE Specificity** | 82.91% | 83.76% | **>= 84.0%** |
| **Target Disease Header Match** | 73.97% | 58.41% | **>= 74.0%** |
| **3-Part Format Compliance** | 100.00% | 100.00% | **100.00%** |

---

## 5. Step 4 — Post-RAFT DPO Alignment (`RLHF/`)

After training `checkpoints/raft_adapter` and verifying its Phase 4 ablation metrics, you can continue with **QLoRA DPO** using `RLHF/train_dpo.py` (dual-adapter reference: one frozen copy of `checkpoints/raft_adapter` as the KL reference, one trainable copy as the DPO policy).

> **API Prerequisite (for Step 5.2):** Set `OPENROUTER_API_KEY=sk-or-v1-...` in `.env` or `RLHF/.env` (or export it in your shell).

Generates fresh `rejected` rollouts directly from `checkpoints/raft_adapter` so DPO targets RAFT's actual errors.

#### 5.1 Generate On-Policy RAFT Candidates (GPU, Auto-Resumable)
Run a quick CPU dry run first to verify paths:
```bash
python3 RLHF/generate_sft_candidates.py \
    --input_file dataset/train_sft.jsonl \
    --adapter_path checkpoints/raft_adapter \
    --limit 2 \
    --dry_run
```

Run the full set (omit `--limit`; auto-resumes by `pair_id`):
```bash
# Full run (1,756 cases — resumes from pilot)
python3 RLHF/generate_sft_candidates.py \
    --input_file dataset/train_sft.jsonl \
    --output_file dataset/dpo_dataset/raft_onpolicy_candidates.jsonl \
    --adapter_path checkpoints/raft_adapter \
    --num_samples 4 \
    --temperature 0.8 \
    --top_p 0.9 \
    --max_new_tokens 384
```

#### 5.2 Triage & Judge Candidates into Raw DPO Pairs (CPU + OpenRouter API)
Preview free deterministic triage first, then run randomized A/B LLM-as-a-Judge with swapped-position confirmation:
```bash
# Free dry-run triage summary
python3 RLHF/judge_onpolicy_dpo.py \
    --input_file dataset/dpo_dataset/raft_onpolicy_candidates.jsonl \
    --model openai/gpt-4.1-mini \
    --dry_run

# Full judge run (auto-resumable; quarantines any judge-preferred RAFT wins for audit)
python3 RLHF/judge_onpolicy_dpo.py \
    --input_file dataset/dpo_dataset/raft_onpolicy_candidates.jsonl \
    --output_file dataset/dpo_dataset/raw_dpo_onpolicy_raft.jsonl \
    --model openai/gpt-4.1-mini \
    --confirm_swapped
```

*(Optional: to avoid API calls entirely and keep only deterministic label/disease error pairs, pass `--triage_only` instead of `--confirm_swapped`.)*

#### 5.3 Filter & Create Leak-Free Train/Val Split (CPU)
Groups 90% train / 10% val strictly by `case_id` and verifies zero overlap with `dataset/test_benchmark.jsonl`:
```bash
python3 RLHF/prepare_dpo_dataset.py \
    --input_file dataset/dpo_dataset/raw_dpo_onpolicy_raft.jsonl \
    --train_output dataset/dpo_dataset/train_dpo_onpolicy_raft.jsonl \
    --val_output dataset/dpo_dataset/val_dpo_onpolicy_raft.jsonl \
    --summary_output dataset/dpo_dataset/dpo_logs/dpo_onpolicy_raft_split_summary.json \
    --min_length_ratio 0.85 \
    --max_length_ratio 1.15 \
    --max_positive_ratio 1.0
```

#### 5.4 Train Post-RAFT QLoRA DPO Adapter (GPU)
First run a CPU dry-run validation (checks schema, adapter files, and zero patient leakage):
```bash
python3 RLHF/train_dpo.py \
    --sft_adapter_path checkpoints/raft_adapter \
    --train_file dataset/dpo_dataset/train_dpo_onpolicy_raft.jsonl \
    --val_file dataset/dpo_dataset/val_dpo_onpolicy_raft.jsonl \
    --dry_run
```

Then run full DPO training on GPU:
```bash
python3 RLHF/train_dpo.py \
    --base_model meta-llama/Llama-3.1-8B-Instruct \
    --sft_adapter_path checkpoints/raft_adapter \
    --train_file dataset/dpo_dataset/train_dpo_onpolicy_raft.jsonl \
    --val_file dataset/dpo_dataset/val_dpo_onpolicy_raft.jsonl \
    --output_dir checkpoints/dpo_onpolicy_raft_8b \
    --beta 0.2 \
    --rpo_alpha 0.1 \
    --learning_rate 5e-6 \
    --num_train_epochs 1.0 \
    --per_device_train_batch_size 2 \
    --gradient_accumulation_steps 8 \
    --max_prompt_length 1536 \
    --max_length 2048 \
    --no_candidate_hint \
    --seed 42
```

The final merged DPO LoRA adapter is saved to `checkpoints/dpo_onpolicy_raft_8b/final_dpo_adapter`.

> **Note on RAG-Context DPO Prompts:** `RLHF/generate_sft_candidates.py` currently generates no-RAG prompts from `train_sft.jsonl`. If you later construct RAG-aware DPO pairs (storing the full `[system, user]` ChatML list in the `"prompt"` field, which `RLHF/train_dpo.py` already preserves), increase `--max_prompt_length 2560 --max_length 3072` (or `3584 / 4096`) to match your RAFT sequence length and prevent truncation.

### 5.5 Evaluate Post-RAFT DPO Across All 3 Ablation Conditions

Re-run the same 3-way matrix on `checkpoints/dpo_onpolicy_raft_8b/final_dpo_adapter` to verify that DPO improves clinical accuracy **without** hurting LightRAG or distractor immunity.

**Slurm (all 3 conditions in one job):**
> **Note:** `raft/eval_raft_ablation.slurm` writes to `eval_results/raft_{lightrag,no_rag,distractor_only}` and `output/raft_{lightrag,no_rag,distractor_only}`. Back up or rename your pre-DPO RAFT eval folders before reusing it, or use the direct CLI commands below to save into separate `raft_dpo_*` directories.

```bash
sbatch --export=ALL,ADAPTER_PATH=/home/koikk/Project/HealthCareAgent/checkpoints/dpo_onpolicy_raft_8b/final_dpo_adapter \
    raft/eval_raft_ablation.slurm
```

**Direct CLI (individual conditions):**
```bash
# Experiment 1: RAFT+DPO + LightRAG
python3 hybrid_eval/evaluate_hybrid.py \
    --eval_mode finetuned \
    --use_lightrag \
    --rag_cache_path eval_results/lightrag_hybrid/retrieved_contexts.jsonl \
    --lightrag_working_dir lightrag_rag_kb_wd \
    --base_model meta-llama/Llama-3.1-8B-Instruct \
    --adapter_path checkpoints/dpo_onpolicy_raft_8b/final_dpo_adapter \
    --dataset_path dataset/test_benchmark.jsonl \
    --no_candidate_hint \
    --output_dir eval_results/raft_dpo_lightrag \
    --report_dir output/raft_dpo_lightrag \
    --bertscore_model microsoft/BiomedNLP-BiomedBERT-base-uncased-abstract-fulltext \
    --max_new_tokens 512 \
    --temperature 0.0

# Experiment 2: RAFT+DPO (No RAG)
python3 hybrid_eval/evaluate_hybrid.py \
    --eval_mode finetuned \
    --base_model meta-llama/Llama-3.1-8B-Instruct \
    --adapter_path checkpoints/dpo_onpolicy_raft_8b/final_dpo_adapter \
    --dataset_path dataset/test_benchmark.jsonl \
    --no_candidate_hint \
    --output_dir eval_results/raft_dpo_no_rag \
    --report_dir output/raft_dpo_no_rag \
    --bertscore_model microsoft/BiomedNLP-BiomedBERT-base-uncased-abstract-fulltext \
    --max_new_tokens 512 \
    --temperature 0.0

# Experiment 3: RAFT+DPO + Distractor-Only
python3 hybrid_eval/evaluate_hybrid.py \
    --eval_mode finetuned \
    --use_lightrag \
    --rag_cache_path dataset/raft_dataset/test_distractor_only_contexts.jsonl \
    --lightrag_working_dir lightrag_rag_kb_wd \
    --base_model meta-llama/Llama-3.1-8B-Instruct \
    --adapter_path checkpoints/dpo_onpolicy_raft_8b/final_dpo_adapter \
    --dataset_path dataset/test_benchmark.jsonl \
    --no_candidate_hint \
    --output_dir eval_results/raft_dpo_distractor_only \
    --report_dir output/raft_dpo_distractor_only \
    --bertscore_model microsoft/BiomedNLP-BiomedBERT-base-uncased-abstract-fulltext \
    --max_new_tokens 512 \
    --temperature 0.0
```

---

## 6. Output Artifacts & Troubleshooting

### Key Output Paths

| Path | Description |
| :--- | :--- |
| `dataset/raft_dataset/train_sft_lightrag_contexts.jsonl` | Resumable LightRAG retrieval cache for `train_sft.jsonl` (1,756 cases) |
| `dataset/raft_dataset/train_raft.jsonl` | Final 60/25/15 RAFT training dataset (1,756 ChatML rows) |
| `dataset/raft_dataset/raft_dataset_summary.json` | Bucket counts, context sources, leakage checks, length percentiles |
| `dataset/raft_dataset/test_distractor_only_contexts.jsonl` | Wrong-disease swapped test cache for Experiment 3 (315 cases) |
| `checkpoints/raft_qlora_runs/` | Intermediate epoch checkpoints |
| `checkpoints/raft_adapter/` | Final RAFT LoRA adapter and tokenizer |
| `eval_results/raft_lightrag/`, `output/raft_lightrag/` | Experiment 1 JSON metrics, records, and Markdown report |
| `eval_results/raft_no_rag/`, `output/raft_no_rag/` | Experiment 2 JSON metrics, records, and Markdown report |
| `eval_results/raft_distractor_only/`, `output/raft_distractor_only/` | Experiment 3 JSON metrics, records, and Markdown report |
| `dataset/dpo_dataset/raft_onpolicy_candidates.jsonl` | On-policy candidate rollouts generated from `checkpoints/raft_adapter` |
| `dataset/dpo_dataset/train_dpo_onpolicy_raft.jsonl` / `val_dpo_onpolicy_raft.jsonl` | Filtered, leak-free RAFT→DPO train/val preference splits |
| `checkpoints/dpo_onpolicy_raft_8b/final_dpo_adapter/` | Final Post-RAFT DPO LoRA adapter |
| `eval_results/raft_dpo_{lightrag,no_rag,distractor_only}/` | Post-RAFT DPO 3-way ablation evaluation outputs |

### Troubleshooting & Monitoring

- **Monitor Slurm jobs and logs:**
  ```bash
  squeue -u $USER
  tail -f logs/raft-build-dataset-*.out
  tail -f logs/raft-qlora-train-*.out
  tail -f logs/raft-ablation-eval-*.out
  ```
- **Interrupted LightRAG context collection:** Re-run `sbatch raft/build_raft_dataset.slurm`. Already-retrieved `pair_id`s in `dataset/raft_dataset/train_sft_lightrag_contexts.jsonl` are automatically skipped.
- **Assistant truncation warning during training:** Check the `--- Pre-Training Token Length Diagnostics ---` section in the training log. If `assistant_truncated > 0`, re-submit with `sbatch raft/train_raft_qlora.slurm --max_seq_length 4096`.
- **OOM with `max_seq_length=4096`:** Lower per-device batch size while preserving effective batch size `16`:
  ```bash
  sbatch raft/train_raft_qlora.slurm --max_seq_length 4096 --batch_size 1 --gradient_accumulation_steps 16
  ```
- **Skip `ADAPTER_PATH` confusion:** If running `sbatch raft/eval_raft_ablation.slurm` with a non-default adapter path, verify whether your Slurm environment forwards exported variables (`sbatch --export=ALL,ADAPTER_PATH=... raft/eval_raft_ablation.slurm`).
