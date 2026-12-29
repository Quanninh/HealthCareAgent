#!/usr/bin/env bash
set -euo pipefail

cd /home/koikk/Project/HealthCareAgent

mkdir -p logs output

export CUDA_VISIBLE_DEVICES=0
export HF_HOME="/data/koikk/huggingface"
export HF_HUB_CACHE="/data/koikk/huggingface/hub"
export HF_DATASETS_CACHE="/data/koikk/huggingface/datasets"
export HF_ASSETS_CACHE="/data/koikk/huggingface/assets"
export HF_XET_CACHE="/data/koikk/huggingface/xet"
export TMPDIR="/data/koikk/tmp"
mkdir -p "$HF_HOME" "$TMPDIR"

PYTHON="/home/koikk/.venv/bin/python"
export PYTHONPATH="/home/koikk/Project/HealthCareAgent:${PYTHONPATH:-}"
export CPATH="/home/koikk/.local/share/uv/python/cpython-3.12.13-linux-x86_64-gnu/include/python3.12:${CPATH:-}"

echo "=========================================================="
echo "Starting Direct Dual Evaluation Pipeline in tmux"
echo "Date: $(date)"
echo "Host: $(hostname)"
echo "CUDA_VISIBLE_DEVICES: $CUDA_VISIBLE_DEVICES"
echo "Python: $("$PYTHON" --version)"
nvidia-smi -L || true
echo "=========================================================="

# -------------------------------------------------------------
# STEP 1: Evaluate 30 Pilot Patient Queries
# -------------------------------------------------------------
echo ""
echo "=========================================================="
echo ">>> STEP 1/2: Evaluating 30 Pilot Patient Queries"
echo "=========================================================="
"$PYTHON" -u rag/lightrag/cli.py \
  --mode evaluate \
  --dataset_type patient_pilot \
  --stage patient_pilot \
  --output_dir output

echo ">>> Step 1/2 completed at $(date)"

# -------------------------------------------------------------
# STEP 2: Evaluate 100 Extracted Clinical Case Prompts
# -------------------------------------------------------------
echo ""
echo "=========================================================="
echo ">>> STEP 2/2: Evaluating 100 Extracted Clinical Cases"
echo "=========================================================="
"$PYTHON" -u rag/lightrag/cli.py \
  --mode evaluate \
  --dataset_type extracted_cases \
  --stage extracted_cases \
  --output_dir output

echo ">>> Step 2/2 completed at $(date)"
echo ""
echo "=========================================================="
echo "=== All Dual Evaluations Completed Successfully at $(date) ==="
echo "=========================================================="
