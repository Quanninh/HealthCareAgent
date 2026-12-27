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
python3 -m unittest test/test_dpo_pipeline.py -v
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
  --base_model meta-llama/Llama-3.1-8B-Instruct \
  --sft_adapter_path checkpoints/final_adapter \
  --train_file dataset/train_dpo.jsonl \
  --val_file dataset/val_dpo.jsonl \
  --output_dir outputs/dpo_qlora \
  --beta 0.2 \
  --rpo_alpha 0.1 \
  --learning_rate 5e-6 \
  --num_train_epochs 1.0 \
  --per_device_train_batch_size 2 \
  --gradient_accumulation_steps 8 \
  --no_candidate_hint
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

---

## 6. On-Policy DPO Workflow (SFT Inference + Deterministic Triage + LLM-as-a-Judge)

Alternative to off-policy synthetic negatives (`generate_dpo_rejected.py`), following `docs/on_policy_dpo_judge_guideline.md`.

### 6.1 Pre-Flight Unit Tests & Dry Runs (No GPU / No API Spend)
```bash
python3 -m unittest test/test_dpo_pipeline.py test/test_onpolicy_dpo_pipeline.py -v

python3 RLHF/generate_sft_candidates.py \
  --input_file dataset/train_sft.jsonl \
  --adapter_path checkpoints/final_adapter \
  --limit 2 \
  --dry_run
```

### 6.2 Step 1 — Generate On-Policy SFT Candidates (GPU, Auto-Resumable)
Pilot on 50 cases first to inspect error yield (`label_mismatch`, `fmt/dis_err`, `non_identical`):
```bash
python3 RLHF/generate_sft_candidates.py \
  --input_file dataset/train_sft.jsonl \
  --output_file dataset/sft_onpolicy_candidates.jsonl \
  --adapter_path checkpoints/final_adapter \
  --num_samples 4 \
  --temperature 0.8 \
  --top_p 0.9 \
  --max_new_tokens 384 \
  --limit 50
```
Full run (omit `--limit`; if error yield is `<15%`, switch `--adapter_path` to `checkpoints/checkpoint-110` or increase `--num_samples` to `6`):
```bash
python3 RLHF/generate_sft_candidates.py \
  --input_file dataset/train_sft.jsonl \
  --output_file dataset/sft_onpolicy_candidates.jsonl \
  --adapter_path checkpoints/final_adapter \
  --num_samples 4 \
  --temperature 0.8 \
  --top_p 0.9 \
  --max_new_tokens 384
```

### 6.3 Step 2 — Dry-Run Deterministic Triage (Free)
```bash
python3 RLHF/judge_onpolicy_dpo.py \
  --input_file dataset/sft_onpolicy_candidates.jsonl \
  --model openai/gpt-4.1-mini \
  --dry_run
```
Optional — write only free deterministic auto-pairs (`FLIP_TO_POSITIVE` / `FLIP_TO_NEGATIVE` / `WRONG_TARGET_DISEASE`):
```bash
python3 RLHF/judge_onpolicy_dpo.py \
  --input_file dataset/sft_onpolicy_candidates.jsonl \
  --output_file dataset/raw_dpo_onpolicy.jsonl \
  --triage_only
```

### 6.4 Step 3 — LLM-as-a-Judge (Randomized A/B, Auto-Resumable)
Pilot on 20 cases first:
```bash
python3 RLHF/judge_onpolicy_dpo.py \
  --input_file dataset/sft_onpolicy_candidates.jsonl \
  --output_file dataset/raw_dpo_onpolicy.jsonl \
  --model openai/gpt-4.1-mini \
  --limit 20
```
**Option A — Single Model + Swapped A/B Confirmation** (keeps only pairs where both passes agree `GT` wins with `clear` margin):
```bash
python3 RLHF/judge_onpolicy_dpo.py \
  --input_file dataset/sft_onpolicy_candidates.jsonl \
  --output_file dataset/raw_dpo_onpolicy.jsonl \
  --model openai/gpt-4.1-mini \
  --confirm_swapped
```
**Option B — Two-Tier Cascade Escalation** (escalates `slight` and `SFT`-preferred verdicts to a stronger judge while still quarantining SFT wins):
```bash
python3 RLHF/judge_onpolicy_dpo.py \
  --input_file dataset/sft_onpolicy_candidates.jsonl \
  --output_file dataset/raw_dpo_onpolicy.jsonl \
  --model openai/gpt-4.1-mini \
  --escalation_model openai/gpt-4.1
```
> Any case where the judge prefers SFT over GT is quarantined to `dataset/dpo_dataset/dpo_logs/judge_sft_preferred_audit.jsonl` for manual review (never auto-flipped).

### 6.5 Step 4 & 5 — Prepare Split, Train DPO & Evaluate
```bash
python3 RLHF/prepare_dpo_dataset.py \
  --input_file dataset/dpo_dataset/raw_dpo_onpolicy.jsonl \
  --train_output dataset/dpo_dataset/train_dpo_onpolicy.jsonl \
  --val_output dataset/dpo_dataset/val_dpo_onpolicy.jsonl \
  --summary_output dataset/dpo_dataset/dpo_logs/dpo_onpolicy_split_summary.json \
  --min_length_ratio 0.85 \
  --max_length_ratio 1.15 \
  --max_positive_ratio 1.0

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

python3 finetune/evaluate_model.py \
  --eval_mode compare \
  --base_model meta-llama/Llama-3.1-8B-Instruct \
  --adapter_path checkpoints/dpo_onpolicy_8b_sft/final_dpo_adapter \
  --dataset_path dataset/test_benchmark.jsonl \
  --output_dir eval_results/dpo_onpolicy_8b_sft
```
