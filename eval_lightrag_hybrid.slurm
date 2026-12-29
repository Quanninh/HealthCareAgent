#!/usr/bin/env bash
#SBATCH --job-name=lightrag-sft-hybrid-eval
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

# Ensure working directory is Project/HealthCareAgent (lightRAG branch)
cd /home/koikk/Project/HealthCareAgent

# Ensure output directories exist
mkdir -p logs /home/koikk/Project/HealthCareAgent/eval_results/lightrag_hybrid /home/koikk/Project/HealthCareAgent/output/lightrag_hybrid

# Define Python executable from local uv virtual environment
PYTHON="/home/koikk/.venv/bin/python"

# Ensure project root is in PYTHONPATH
export PYTHONPATH="/home/koikk/Project/HealthCareAgent:${PYTHONPATH:-}"

# Provide Python.h header path for Triton CUDA JIT compilation
export CPATH="/home/koikk/.local/share/uv/python/cpython-3.12.13-linux-x86_64-gnu/include/python3.12:${CPATH:-}"

# Redirect Hugging Face cache and temp directories to large /data volume
export HF_HOME="/data/koikk/huggingface"
export HF_HUB_CACHE="/data/koikk/huggingface/hub"
export HF_DATASETS_CACHE="/data/koikk/huggingface/datasets"
export HF_ASSETS_CACHE="/data/koikk/huggingface/assets"
export HF_XET_CACHE="/data/koikk/huggingface/xet"
export TMPDIR="/data/koikk/tmp"
export WANDB_DIR="/data/koikk/tmp/wandb"
export WANDB_CACHE_DIR="/data/koikk/tmp/wandb_cache"
mkdir -p "$HF_HOME" "$TMPDIR" "$WANDB_DIR" "$WANDB_CACHE_DIR"

# Safely extract only HF_TOKEN (avoid sourcing CUDA_VISIBLE_DEVICES from .env)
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

echo "=== Environment Info ==="
echo "Date: $(date)"
echo "Host: $(hostname)"
echo "Slurm Job ID: ${SLURM_JOB_ID:-local}"
echo "CUDA_VISIBLE_DEVICES: ${CUDA_VISIBLE_DEVICES:-unset}"
echo "HF_TOKEN configured: $([ -n "${HF_TOKEN:-}" ] && echo yes || echo no)"
echo "Python: $("$PYTHON" --version)"
nvidia-smi -L || true
echo "========================"

# Default execution arguments (override any flag by passing CLI args to sbatch):
#   Full Base+LightRAG vs. SFT+LightRAG comparison (315 held-out test cases):
#     sbatch eval_lightrag_hybrid.slurm
#   Quick 4-sample GPU smoke test:
#     sbatch --job-name=lightrag-sft-smoke --time=01:00:00 eval_lightrag_hybrid.slurm --max_samples 4 --output_dir /home/koikk/Project/HealthCareAgent/eval_results/lightrag_hybrid_smoke --report_dir /home/koikk/Project/HealthCareAgent/output/lightrag_hybrid_smoke
DEFAULT_ARGS=(
    --eval_mode compare
    --use_lightrag
    --lightrag_working_dir /home/koikk/Project/HealthCareAgent/lightrag_rag_kb_wd
    --lightrag_mode mix
    --lightrag_top_k 10
    --lightrag_chunk_top_k 5
    --lightrag_max_entity_tokens 600
    --lightrag_max_relation_tokens 600
    --lightrag_max_total_tokens 1500
    --base_model meta-llama/Llama-3.1-8B-Instruct
    --adapter_path /home/koikk/Project/HealthCareAgent/checkpoints/final_adapter
    --dataset_path dataset/test_benchmark.jsonl
    --no_candidate_hint
    --output_dir /home/koikk/Project/HealthCareAgent/eval_results/lightrag_hybrid
    --report_dir /home/koikk/Project/HealthCareAgent/output/lightrag_hybrid
    --bertscore_model microsoft/BiomedNLP-BiomedBERT-base-uncased-abstract-fulltext
    --max_new_tokens 512
    --temperature 0.0
)

CMD_ARGS=("${DEFAULT_ARGS[@]}")
if [ "$#" -gt 0 ]; then
    CMD_ARGS+=("$@")
fi

echo ">>> Starting Hybrid LightRAG + SFT Evaluation with arguments: ${CMD_ARGS[*]}"
"$PYTHON" -u hybrid_eval/evaluate_hybrid.py "${CMD_ARGS[@]}"

# Automatically generate 4-way comparison report when invoked with default args
if [ "$#" -eq 0 ] && \
   [ -f "/home/koikk/HealthCareAgent/eval_results/comparison_summary.json" ] && \
   [ -f "/home/koikk/Project/HealthCareAgent/eval_results/lightrag_hybrid/comparison_summary.json" ]; then
    echo ">>> Generating 4-way comparison report (Base vs SFT vs Base+LightRAG vs SFT+LightRAG)..."
    "$PYTHON" -u hybrid_eval/generate_4way_comparison.py \
        --no_rag_summary /home/koikk/HealthCareAgent/eval_results/comparison_summary.json \
        --rag_summary /home/koikk/Project/HealthCareAgent/eval_results/lightrag_hybrid/comparison_summary.json \
        --output_path /home/koikk/Project/HealthCareAgent/output/lightrag_hybrid/comparison_4way_rag_sft.md
fi

echo "=== Hybrid LightRAG + SFT Evaluation completed successfully at $(date) ==="
