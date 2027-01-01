#!/usr/bin/env bash
#SBATCH --job-name=raft-qlora-train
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
mkdir -p logs /home/koikk/HealthCareAgent/checkpoints/raft_qlora_runs /home/koikk/HealthCareAgent/checkpoints/raft_adapter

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

echo "=== Environment Info ==="
echo "Date: $(date)"
echo "Host: $(hostname)"
echo "Slurm Job ID: ${SLURM_JOB_ID:-local}"
echo "CUDA_VISIBLE_DEVICES: ${CUDA_VISIBLE_DEVICES:-unset}"
echo "HF_TOKEN configured: $([ -n "${HF_TOKEN:-}" ] && echo yes || echo no)"
echo "Python: $("$PYTHON" --version)"
nvidia-smi -L || true
echo "========================"

DEFAULT_ARGS=(
    --model_name_or_path meta-llama/Llama-3.1-8B-Instruct
    --dataset_path /home/koikk/HealthCareAgent/dataset/raft_dataset/train_raft.jsonl
    --output_dir /home/koikk/HealthCareAgent/checkpoints/raft_qlora_runs
    --final_adapter_dir /home/koikk/HealthCareAgent/checkpoints/raft_adapter
    --max_seq_length 4096
    --batch_size 2
    --gradient_accumulation_steps 8
    --learning_rate 1e-4
    --epochs 2
    --warmup_ratio 0.05
    --lr_scheduler_type cosine
    --lora_r 16
    --lora_alpha 32
    --lora_dropout 0.05
    --seed 42
    --report_to wandb
    --wandb_entity HealthCareAgent
    --wandb_project health_care_agent
    --wandb_run_name raft_qlora_8b_sft_4096
    --wandb_tags raft,qlora,8b,lightrag
)

CMD_ARGS=("${DEFAULT_ARGS[@]}")
if [ "$#" -gt 0 ]; then
    CMD_ARGS+=("$@")
fi

echo ">>> Starting RAFT QLoRA training with arguments: ${CMD_ARGS[*]}"
"$PYTHON" -u raft/train_raft_qlora.py "${CMD_ARGS[@]}"

echo "=== RAFT QLoRA training completed successfully at $(date) ==="
