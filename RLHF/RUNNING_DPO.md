# Running Commands Guide — Post-SFT DPO Pipeline (`RLHF/`)

All commands below assume you are running from the **repository root** (`HealthCareAgent/`).

---

## 0. Prerequisites & Environment

1. Install dependencies (including `openai>=1.0.0`):
   ```bash
   pip install -r requirements.txt
   ```
2. Add your API keys to `RLHF/.env` (or repo root `.env`, or export them in your shell):
   ```env
   OPENROUTER_API_KEY=sk-or-v1-...
   HF_TOKEN=hf_...
   ```

---

## 1. Pre-Flight Checks (No API Spend / No GPU)

Run the DPO unit test suite:
```bash
python3 -m unittest RLHF/test_dpo_pipeline.py -v
```

Preview generated API prompts on 2 training records without calling OpenRouter:
```bash
python3 RLHF/generate_dpo_rejected.py \
  --input_file dataset/train_sft.jsonl \
  --limit 2 \
  --dry_run
```

---

## 2. Generate `rejected` Responses via OpenRouter (`openai/gpt-4o-mini`)

### 2.1 Pilot Run (20 cases — inspect output quality before scaling)
```bash
python3 RLHF/generate_dpo_rejected.py \
  --model openai/gpt-4o-mini \
  --input_file dataset/train_sft.jsonl \
  --output_file dataset/raw_dpo_pairs.jsonl \
  --limit 20
```

### 2.2 Full Run (auto-resumes from existing `pair_id`s)
```bash
python3 RLHF/generate_dpo_rejected.py \
  --model openai/gpt-4o-mini \
  --input_file dataset/train_sft.jsonl \
  --output_file dataset/raw_dpo_pairs.jsonl
```

> **Note:** `include_candidate_hint` defaults to `False` (open-ended diagnosis prompt). Pass `--include_candidate_hint` if you want candidate verification prompts instead.

---

## 3. Filter Pairs & Create Leak-Free Train/Val Split

Keep all valid pairs (90% train / 10% val grouped strictly by `case_id`, with zero leakage against `dataset/test_benchmark.jsonl`):
```bash
python3 RLHF/prepare_dpo_dataset.py \
  --input_file dataset/raw_dpo_pairs.jsonl \
  --train_output dataset/train_dpo.jsonl \
  --val_output dataset/val_dpo.jsonl \
  --summary_output dataset/dpo_split_summary.json
```

Optional — cap `POSITIVE:NEGATIVE` ratio (e.g., `1.2` keeps all `NEGATIVE` pairs and subsamples `POSITIVE` pairs):
```bash
python3 RLHF/prepare_dpo_dataset.py \
  --input_file dataset/raw_dpo_pairs.jsonl \
  --train_output dataset/train_dpo.jsonl \
  --val_output dataset/val_dpo.jsonl \
  --summary_output dataset/dpo_split_summary.json \
  --max_positive_ratio 1.2
```

---

## 4. Post-SFT QLoRA DPO Training (Dual-Adapter Reference)

### 4.1 Dry-Run Dataset & Adapter Check (CPU-safe)
```bash
python3 RLHF/train_dpo.py \
  --sft_adapter_path checkpoints/final_adapter \
  --train_file dataset/train_dpo.jsonl \
  --val_file dataset/val_dpo.jsonl \
  --dry_run
```

### 4.2 Full DPO Training (GPU)
```bash
python3 RLHF/train_dpo.py \
  --base_model meta-llama/Meta-Llama-3-8B-Instruct \
  --sft_adapter_path checkpoints/final_adapter \
  --train_file dataset/train_dpo.jsonl \
  --val_file dataset/val_dpo.jsonl \
  --output_dir outputs/dpo_qlora \
  --beta 0.1 \
  --rpo_alpha 0.5 \
  --learning_rate 2e-5 \
  --num_train_epochs 1.0 \
  --per_device_train_batch_size 2 \
  --gradient_accumulation_steps 8
```

The trained adapter is saved to `outputs/dpo_qlora/final_dpo_adapter`.

---

## 5. Post-DPO Evaluation on `dataset/test_benchmark.jsonl`

```bash
python3 finetune/evaluate_model.py \
  --eval_mode compare \
  --model_name_or_path meta-llama/Meta-Llama-3-8B-Instruct \
  --adapter_path outputs/dpo_qlora/final_dpo_adapter \
  --dataset_path dataset/test_benchmark.jsonl \
  --output_dir eval_results/dpo_comparison
```
