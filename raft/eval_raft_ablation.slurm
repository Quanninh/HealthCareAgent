#!/usr/bin/env bash
#SBATCH --job-name=raft-ablation-eval
#SBATCH --partition=gpu
#SBATCH --account=lab
#SBATCH --qos=normal
#SBATCH --gres=gpu:a100:1
#SBATCH --cpus-per-task=12
#SBATCH --mem=48G
#SBATCH --time=24:00:00
#SBATCH --output=logs/%x-%j.out
#SBATCH --error=logs/%x-%j.err

set -euo pipefail

cd /home/koikk/HealthCareAgent
mkdir -p logs \
    /home/koikk/HealthCareAgent/dataset/raft_dataset \
    /home/koikk/HealthCareAgent/eval_results/raft_lightrag \
    /home/koikk/HealthCareAgent/output/raft_lightrag \
    /home/koikk/HealthCareAgent/eval_results/raft_no_rag \
    /home/koikk/HealthCareAgent/output/raft_no_rag \
    /home/koikk/HealthCareAgent/eval_results/raft_distractor_only \
    /home/koikk/HealthCareAgent/output/raft_distractor_only

PYTHON="/home/koikk/.venv/bin/python"
export PYTHONPATH="/home/koikk/HealthCareAgent:${PYTHONPATH:-}"
export CPATH="/home/koikk/.local/share/uv/python/cpython-3.12.13-linux-x86_64-gnu/include/python3.12:${CPATH:-}"

export HF_HOME="/data/koikk/huggingface"
export HF_HUB_CACHE="/data/koikk/huggingface/hub"
export HF_DATASETS_CACHE="/data/koikk/huggingface/datasets"
export HF_ASSETS_CACHE="/data/koikk/huggingface/assets"
export HF_XET_CACHE="/data/koikk/huggingface/xet"
export TMPDIR="/data/koikk/tmp"
export WANDB_DIR="/data/koikk/tmp/wandb"
export WANDB_CACHE_DIR="/data/koikk/tmp/wandb_cache"
mkdir -p "$HF_HOME" "$TMPDIR" "$WANDB_DIR" "$WANDB_CACHE_DIR"

if [ -z "${HF_TOKEN:-}" ]; then
    HF_TOKEN="$("$PYTHON" -c '
import os
for p in (
    "/home/koikk/Project/HealthCareAgent/.env",
    "/home/koikk/HealthCareAgent/.env",
):
    if not os.path.isfile(p):
        continue
    with open(p, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export "):].strip()
            k, v = line.split("=", 1)
            if k.strip() == "HF_TOKEN":
                val = v.strip().strip("\"").strip("\x27")
                if val:
                    print(val)
                    raise SystemExit(0)
')" || true
    if [ -n "${HF_TOKEN:-}" ]; then
        export HF_TOKEN
    fi
fi

ADAPTER_PATH="${ADAPTER_PATH:-/home/koikk/HealthCareAgent/checkpoints/raft_adapter}"
BASE_MODEL="${BASE_MODEL:-meta-llama/Llama-3.1-8B-Instruct}"
TEST_DATASET="/home/koikk/HealthCareAgent/dataset/test_benchmark.jsonl"
REAL_RAG_CACHE="/home/koikk/HealthCareAgent/eval_results/lightrag_hybrid/retrieved_contexts.jsonl"
DISTRACTOR_CACHE="/home/koikk/HealthCareAgent/dataset/raft_dataset/test_distractor_only_contexts.jsonl"
BERTSCORE_MODEL="microsoft/BiomedNLP-BiomedBERT-base-uncased-abstract-fulltext"

echo "=== Phase 4 RAFT Ablation Evaluation ==="
echo "Date: $(date)"
echo "Adapter: $ADAPTER_PATH"
echo "Base Model: $BASE_MODEL"
nvidia-smi -L || true
echo "========================================="

# Experiment 1: RAFT + LightRAG (reuses cached test LightRAG contexts)
echo ">>> [1/3] Running RAFT + LightRAG..."
"$PYTHON" -u hybrid_eval/evaluate_hybrid.py \
    --eval_mode finetuned \
    --use_lightrag \
    --rag_cache_path "$REAL_RAG_CACHE" \
    --lightrag_working_dir /home/koikk/HealthCareAgent/lightrag_rag_kb_wd \
    --base_model "$BASE_MODEL" \
    --adapter_path "$ADAPTER_PATH" \
    --dataset_path "$TEST_DATASET" \
    --no_candidate_hint \
    --output_dir /home/koikk/HealthCareAgent/eval_results/raft_lightrag \
    --report_dir /home/koikk/HealthCareAgent/output/raft_lightrag \
    --bertscore_model "$BERTSCORE_MODEL" \
    --max_new_tokens 512 \
    --temperature 0.0 \
    --wandb_log \
    --wandb_entity HealthCareAgent \
    --wandb_project health_care_agent \
    --wandb_run_name eval_raft_lightrag \
    --wandb_tags raft,eval,lightrag

# Experiment 2: RAFT (No RAG)
echo ">>> [2/3] Running RAFT (No RAG)..."
"$PYTHON" -u hybrid_eval/evaluate_hybrid.py \
    --eval_mode finetuned \
    --base_model "$BASE_MODEL" \
    --adapter_path "$ADAPTER_PATH" \
    --dataset_path "$TEST_DATASET" \
    --no_candidate_hint \
    --output_dir /home/koikk/HealthCareAgent/eval_results/raft_no_rag \
    --report_dir /home/koikk/HealthCareAgent/output/raft_no_rag \
    --bertscore_model "$BERTSCORE_MODEL" \
    --max_new_tokens 512 \
    --temperature 0.0 \
    --wandb_log \
    --wandb_entity HealthCareAgent \
    --wandb_project health_care_agent \
    --wandb_run_name eval_raft_no_rag \
    --wandb_tags raft,eval,no_rag

# Experiment 3: RAFT + Distractor-Only (shuffled wrong-disease contexts)
echo ">>> [3/3] Ensuring distractor-only cache exists and running RAFT + Distractor-Only..."
if [ ! -f "$DISTRACTOR_CACHE" ]; then
    "$PYTHON" -u raft/build_distractor_eval_cache.py \
        --input_cache "$REAL_RAG_CACHE" \
        --output_cache "$DISTRACTOR_CACHE" \
        --seed 42
fi

"$PYTHON" -u hybrid_eval/evaluate_hybrid.py \
    --eval_mode finetuned \
    --use_lightrag \
    --rag_cache_path "$DISTRACTOR_CACHE" \
    --lightrag_working_dir /home/koikk/HealthCareAgent/lightrag_rag_kb_wd \
    --base_model "$BASE_MODEL" \
    --adapter_path "$ADAPTER_PATH" \
    --dataset_path "$TEST_DATASET" \
    --no_candidate_hint \
    --output_dir /home/koikk/HealthCareAgent/eval_results/raft_distractor_only \
    --report_dir /home/koikk/HealthCareAgent/output/raft_distractor_only \
    --bertscore_model "$BERTSCORE_MODEL" \
    --max_new_tokens 512 \
    --temperature 0.0 \
    --wandb_log \
    --wandb_entity HealthCareAgent \
    --wandb_project health_care_agent \
    --wandb_run_name eval_raft_distractor_only \
    --wandb_tags raft,eval,distractor_only

echo "=== All 3 Phase 4 RAFT Ablation evaluations completed at $(date) ==="
