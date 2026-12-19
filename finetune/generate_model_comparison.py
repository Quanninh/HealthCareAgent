"""Generates a side-by-side Markdown report comparing 8B and 3B QLoRA fine-tuning and evaluation."""

import argparse
import ast
import glob
import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def _fmt_pct(val: Optional[float]) -> str:
    if val is None:
        return "—"
    return f"{val * 100:.2f}%"


def _fmt_signed_pct(val: Optional[float]) -> str:
    if val is None:
        return "—"
    sign = "+" if val >= 0 else ""
    return f"{sign}{val * 100:.2f}%"


def _fmt_float(val: Optional[float], digits: int = 4) -> str:
    if val is None:
        return "—"
    return f"{val:.{digits}f}"


def _fmt_signed_float(val: Optional[float], digits: int = 4) -> str:
    if val is None:
        return "—"
    sign = "+" if val >= 0 else ""
    return f"{sign}{val:.{digits}f}"


def _fmt_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "—"
    secs = int(round(seconds))
    hrs, rem = divmod(secs, 3600)
    mins, sec = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs}h {mins}m {sec}s ({secs:,}s)"
    return f"{mins}m {sec}s ({secs:,}s)"


def _parse_utc_date(date_str: str) -> Optional[datetime]:
    cleaned = " ".join(date_str.strip().split())
    # Strip timezone token like 'UTC' before parsing
    parts = cleaned.split()
    if len(parts) == 6 and parts[4].isalpha():
        cleaned = " ".join(parts[:4] + [parts[5]])
    try:
        return datetime.strptime(cleaned, "%a %b %d %H:%M:%S %Y").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def get_dir_size_mb(path: str) -> Optional[float]:
    if not path or not os.path.isdir(path):
        return None
    total_bytes = 0
    for root, _, files in os.walk(path):
        for fname in files:
            fpath = os.path.join(root, fname)
            if os.path.isfile(fpath):
                total_bytes += os.path.getsize(fpath)
    return total_bytes / (1024.0 * 1024.0)


def parse_training_log(log_path: str) -> Dict[str, Any]:
    """Parse Slurm stdout from train_qlora.py for model config, params, and step metrics."""
    info: Dict[str, Any] = {
        "log_path": log_path,
        "base_model": None,
        "candidate_hint": None,
        "label_filter": None,
        "dataset_path": None,
        "gpu": None,
        "trainable_params": None,
        "all_params": None,
        "trainable_pct": None,
        "step_metrics": [],
        "final_summary": {},
        "initial_step": {},
        "epoch1_step": {},
        "epoch2_step": {},
    }
    if not log_path or not os.path.isfile(log_path):
        return info

    with open(log_path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if line.startswith("Base Model:"):
                info["base_model"] = line.split(":", 1)[1].strip()
            elif line.startswith("Candidate Hint:"):
                info["candidate_hint"] = line.split(":", 1)[1].strip()
            elif line.startswith("Label Filter:"):
                info["label_filter"] = line.split(":", 1)[1].strip()
            elif line.startswith("Dataset Path:"):
                info["dataset_path"] = line.split(":", 1)[1].strip()
            elif line.startswith("GPU 0:"):
                info["gpu"] = line.split(":", 1)[1].strip()
            elif line.startswith("trainable params:"):
                m = re.search(
                    r"trainable params:\s*([\d,]+)\s*\|\|\s*all params:\s*([\d,]+)\s*\|\|\s*trainable%:\s*([\d.]+)",
                    line,
                )
                if m:
                    info["trainable_params"] = int(m.group(1).replace(",", ""))
                    info["all_params"] = int(m.group(2).replace(",", ""))
                    info["trainable_pct"] = float(m.group(3))
            elif line.startswith("{") and line.endswith("}"):
                try:
                    raw_dict = ast.literal_eval(line)
                except Exception:
                    continue
                if not isinstance(raw_dict, dict):
                    continue
                parsed: Dict[str, float] = {}
                for k, v in raw_dict.items():
                    try:
                        parsed[k] = float(v)
                    except (TypeError, ValueError):
                        pass
                if "train_runtime" in parsed:
                    info["final_summary"] = parsed
                elif "loss" in parsed:
                    info["step_metrics"].append(parsed)

    steps = info["step_metrics"]
    if steps:
        info["initial_step"] = steps[0]
        info["epoch2_step"] = steps[-1]
        for st in steps:
            if abs(st.get("epoch", -1.0) - 1.0) < 1e-4:
                info["epoch1_step"] = st
                break

    return info


def parse_eval_log(log_path: Optional[str]) -> Dict[str, Any]:
    """Parse Slurm stdout from evaluate_model.py for job metadata and wall-clock runtime."""
    info: Dict[str, Any] = {
        "log_path": log_path,
        "job_id": None,
        "candidate_hint": None,
        "base_model": None,
        "adapter_path": None,
        "gpu": None,
        "start_utc": None,
        "end_utc": None,
        "elapsed_seconds": None,
    }
    if not log_path or not os.path.isfile(log_path):
        return info

    with open(log_path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if line.startswith("Date:"):
                info["start_utc"] = _parse_utc_date(line.split("Date:", 1)[1])
            elif line.startswith("Slurm Job ID:"):
                info["job_id"] = line.split(":", 1)[1].strip()
            elif line.startswith("GPU 0:"):
                info["gpu"] = line.split(":", 1)[1].strip()
            elif line.startswith("Candidate Hint:"):
                info["candidate_hint"] = line.split(":", 1)[1].strip()
            elif line.startswith("Base Model:"):
                info["base_model"] = line.split(":", 1)[1].strip()
            elif line.startswith("LoRA Adapter:"):
                info["adapter_path"] = line.split(":", 1)[1].strip()
            elif "Evaluation completed successfully at" in line:
                ts_part = line.split("completed successfully at", 1)[1].rstrip("= ").strip()
                info["end_utc"] = _parse_utc_date(ts_part)

    if info["start_utc"] is not None:
        end_dt = info["end_utc"] or datetime.now(timezone.utc)
        info["elapsed_seconds"] = max(0.0, (end_dt - info["start_utc"]).total_seconds())

    return info


def _find_latest_eval_log_8b(logs_dir: str = "/home/koikk/HealthCareAgent/logs") -> Optional[str]:
    candidates = sorted(glob.glob(os.path.join(logs_dir, "qlora-eval-clinical-*.out")))
    if not candidates:
        return None
    candidates.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return candidates[0]


def _load_json(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _confusion_row(label: str, lad: Dict[str, Any]) -> str:
    pos = lad.get("positive_metrics", {})
    neg = lad.get("negative_metrics", {})
    return (
        f"| {label} "
        f"| {pos.get('true_positives', 0)} "
        f"| {pos.get('false_negatives', 0)} "
        f"| {neg.get('true_negatives', 0)} "
        f"| {neg.get('false_positives', 0)} "
        f"| {_fmt_pct(pos.get('sensitivity_recall'))} "
        f"| {_fmt_pct(neg.get('specificity_rule_out_accuracy'))} "
        f"| {_fmt_pct(pos.get('precision_ppv'))} "
        f"| {_fmt_pct(neg.get('precision_npv'))} "
        f"| {_fmt_pct(lad.get('balanced_accuracy'))} "
        f"| {_fmt_pct(lad.get('macro_f1'))} |"
    )


def render_model_comparison_markdown(
    train_8b: Dict[str, Any],
    train_3b: Dict[str, Any],
    adapter_size_8b: Optional[float],
    adapter_size_3b: Optional[float],
    eval_8b: Dict[str, Any],
    eval_3b: Dict[str, Any],
    eval_log_8b: Dict[str, Any],
    eval_log_3b: Dict[str, Any],
    adapter_8b_path: str,
    adapter_3b_path: str,
) -> str:
    """Render the full 8B vs. 3B fine-tuning and evaluation comparison Markdown."""
    c8 = eval_8b["comparison"]
    c3 = eval_3b["comparison"]
    b8 = eval_8b["base_metrics"]
    f8 = eval_8b["finetuned_metrics"]
    b3 = eval_3b["base_metrics"]
    f3 = eval_3b["finetuned_metrics"]

    meta8 = eval_8b.get("metadata") or {}
    meta3 = eval_3b.get("metadata") or {}

    base_model_8b = train_8b.get("base_model") or meta8.get("base_model") or "meta-llama/Llama-3.1-8B-Instruct"
    base_model_3b = train_3b.get("base_model") or meta3.get("base_model") or "meta-llama/Llama-3.2-3B-Instruct"

    hint_eval_8b = eval_log_8b.get("candidate_hint") or "Unknown"
    hint_eval_3b = eval_log_3b.get("candidate_hint") or "Unknown"
    parity_warning = ""
    if hint_eval_8b != hint_eval_3b and "Unknown" not in (hint_eval_8b, hint_eval_3b):
        parity_warning = (
            f"\n> **Note:** Evaluation prompt parity mismatch detected — "
            f"8B eval ran with `Candidate Hint: {hint_eval_8b}`, while "
            f"3B eval ran with `Candidate Hint: {hint_eval_3b}`.\n"
        )

    t8_fin = train_8b.get("final_summary", {})
    t3_fin = train_3b.get("final_summary", {})
    rt8 = t8_fin.get("train_runtime")
    rt3 = t3_fin.get("train_runtime")
    speedup = (rt8 / rt3) if (rt8 and rt3 and rt3 > 0) else None

    f8_lad = f8.get("label_aware_diagnostics", {})
    f3_lad = f3.get("label_aware_diagnostics", {})
    b8_lad = b8.get("label_aware_diagnostics", {})
    b3_lad = b3.get("label_aware_diagnostics", {})

    f8_sem = f8.get("semantic_evaluation", {})
    f3_sem = f3.get("semantic_evaluation", {})
    b8_sem = b8.get("semantic_evaluation", {})
    b3_sem = b3.get("semantic_evaluation", {})

    f8_clin = f8.get("clinical_semantic_evaluation", {})
    f3_clin = f3.get("clinical_semantic_evaluation", {})
    b8_clin = b8.get("clinical_semantic_evaluation", {})
    b3_clin = b3.get("clinical_semantic_evaluation", {})

    f8_prot = f8.get("protocol_adherence", {})
    f3_prot = f3.get("protocol_adherence", {})
    f8_lex = f8.get("lexical_overlap", {})
    f3_lex = f3.get("lexical_overlap", {})
    b8_lex = b8.get("lexical_overlap", {})
    b3_lex = b3.get("lexical_overlap", {})

    tr8 = c8.get("case_transitions", {})
    tr3 = c3.get("case_transitions", {})

    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    lines: List[str] = [
        "# QLoRA Fine-Tuning & Evaluation Comparison: Llama-3.1-8B vs. Llama-3.2-3B",
        "",
        "Side-by-side comparison of QLoRA supervised fine-tuning (`dataset/train_sft.jsonl`, 1,756 cases) and held-out benchmark evaluation (`dataset/test_benchmark.jsonl`, 315 cases across 17 infectious diseases).",
        parity_warning.rstrip() if parity_warning else "",
        "## Run Setup & Experimental Parity",
        "",
        "| Setting | 8B Model (`Llama-3.1-8B`) | 3B Model (`Llama-3.2-3B`) |",
        "| :--- | :--- | :--- |",
        f"| **Base Model** | `{base_model_8b}` | `{base_model_3b}` |",
        f"| **Adapter Path** | `{adapter_8b_path}` | `{adapter_3b_path}` |",
        f"| **Adapter Size** | {f'{adapter_size_8b:.1f} MB' if adapter_size_8b is not None else '—'} | {f'{adapter_size_3b:.1f} MB' if adapter_size_3b is not None else '—'} |",
        f"| **Train Candidate Hint** | `{train_8b.get('candidate_hint') or '—'}` | `{train_3b.get('candidate_hint') or '—'}` |",
        f"| **Eval Candidate Hint** | `{hint_eval_8b}` | `{hint_eval_3b}` |",
        f"| **Label Filter** | `{train_8b.get('label_filter') or 'all'}` | `{train_3b.get('label_filter') or 'all'}` |",
        f"| **QLoRA Config** | 4-bit NF4, `r=16`, `alpha=32`, `epochs=2`, `lr=2e-4` | 4-bit NF4, `r=16`, `alpha=32`, `epochs=2`, `lr=2e-4` |",
        f"| **GPU Hardware** | {train_8b.get('gpu') or 'NVIDIA A100-PCIE-40GB'} | {train_3b.get('gpu') or 'NVIDIA A100-PCIE-40GB'} |",
        f"| **BERTScore Backend** | `{f8_sem.get('bertscore_backend', '—')}` | `{f3_sem.get('bertscore_backend', '—')}` |",
        f"| **Eval Wall-Clock Time** | {_fmt_duration(eval_log_8b.get('elapsed_seconds'))} | {_fmt_duration(eval_log_3b.get('elapsed_seconds'))} |",
        f"| **Generated At** | {now_utc} | {now_utc} |",
        "",
    ]
    # Remove accidental extra blank line if parity_warning was empty
    lines = [ln for idx, ln in enumerate(lines) if not (ln == "" and idx > 0 and lines[idx - 1] == "")]

    # Executive Summary
    bal_diff = (f8_lad.get("balanced_accuracy") or 0.0) - (f3_lad.get("balanced_accuracy") or 0.0)
    f1_diff = (f8_lad.get("macro_f1") or 0.0) - (f3_lad.get("macro_f1") or 0.0)
    sens_diff = (f8_lad.get("positive_metrics", {}).get("sensitivity_recall") or 0.0) - (
        f3_lad.get("positive_metrics", {}).get("sensitivity_recall") or 0.0
    )
    spec_diff = (f8_lad.get("negative_metrics", {}).get("specificity_rule_out_accuracy") or 0.0) - (
        f3_lad.get("negative_metrics", {}).get("specificity_rule_out_accuracy") or 0.0
    )
    bs_diff = (f8_sem.get("bertscore_f1") or 0.0) - (f3_sem.get("bertscore_f1") or 0.0)

    lines.extend([
        "## Executive Summary",
        "",
        f"- **Training Speed & Footprint:** 3B trained **{speedup:.2f}x faster** ({_fmt_duration(rt3)} vs. {_fmt_duration(rt8)}) with **42% fewer LoRA params** (24.3M vs. 41.9M) and a smaller adapter ({adapter_size_3b:.1f} MB vs. {adapter_size_8b:.1f} MB)." if speedup and adapter_size_3b and adapter_size_8b else "- **Training Speed & Footprint:** See Fine-Tuning Comparison table below.",
        f"- **Training Convergence:** 8B achieved lower final loss (**{_fmt_float(train_8b['epoch2_step'].get('loss'))}** vs. **{_fmt_float(train_3b['epoch2_step'].get('loss'))}**) and higher token accuracy (**{_fmt_pct(train_8b['epoch2_step'].get('mean_token_accuracy'))}** vs. **{_fmt_pct(train_3b['epoch2_step'].get('mean_token_accuracy'))}**).",
        f"- **Diagnostic Adjudication (FT 8B vs. FT 3B):** Balanced Accuracy **{_fmt_pct(f8_lad.get('balanced_accuracy'))}** vs. **{_fmt_pct(f3_lad.get('balanced_accuracy'))}** ({_fmt_signed_pct(bal_diff)}); Binary Macro-F1 **{_fmt_pct(f8_lad.get('macro_f1'))}** vs. **{_fmt_pct(f3_lad.get('macro_f1'))}** ({_fmt_signed_pct(f1_diff)}).",
        f"- **Sensitivity vs. Specificity:** POSITIVE Sensitivity **{_fmt_pct(f8_lad.get('positive_metrics', {}).get('sensitivity_recall'))}** vs. **{_fmt_pct(f3_lad.get('positive_metrics', {}).get('sensitivity_recall'))}** ({_fmt_signed_pct(sens_diff)}); NEGATIVE Specificity **{_fmt_pct(f8_lad.get('negative_metrics', {}).get('specificity_rule_out_accuracy'))}** vs. **{_fmt_pct(f3_lad.get('negative_metrics', {}).get('specificity_rule_out_accuracy'))}** ({_fmt_signed_pct(spec_diff)}).",
        f"- **Clinical Adjudication Success & Net Gain:** 8B reached **{_fmt_pct(f8_clin.get('fair_clinical_success_rate'))}** ({f8_clin.get('fair_clinical_success_count', 0)}/315, net **{tr8.get('net_clinical_gain', 0):+d}** over 8B base) vs. 3B at **{_fmt_pct(f3_clin.get('fair_clinical_success_rate'))}** ({f3_clin.get('fair_clinical_success_count', 0)}/315, net **{tr3.get('net_clinical_gain', 0):+d}** over 3B base).",
        f"- **Semantic & Lexical Quality:** BERTScore F1 **{_fmt_float(f8_sem.get('bertscore_f1'))}** vs. **{_fmt_float(f3_sem.get('bertscore_f1'))}** ({_fmt_signed_float(bs_diff)}); ROUGE-L Recall **{_fmt_float(f8_lex.get('mean_rougeL_recall'))}** vs. **{_fmt_float(f3_lex.get('mean_rougeL_recall'))}**; Avg Hallucinations/Case **{_fmt_float(f8_clin.get('avg_hallucinations_per_case'), 2)}** vs. **{_fmt_float(f3_clin.get('avg_hallucinations_per_case'), 2)}**.",
        "",
    ])

    # Section 1: Fine-tuning comparison
    t8_i, t8_e1, t8_e2 = train_8b.get("initial_step", {}), train_8b.get("epoch1_step", {}), train_8b.get("epoch2_step", {})
    t3_i, t3_e1, t3_e2 = train_3b.get("initial_step", {}), train_3b.get("epoch1_step", {}), train_3b.get("epoch2_step", {})

    samp_8 = t8_fin.get("train_samples_per_second")
    samp_3 = t3_fin.get("train_samples_per_second")
    samp_ratio = f"3B {samp_3 / samp_8:.2f}x" if (samp_8 and samp_3 and samp_8 > 0) else "—"

    step_8 = t8_fin.get("train_steps_per_second")
    step_3 = t3_fin.get("train_steps_per_second")
    step_ratio = f"3B {step_3 / step_8:.2f}x" if (step_8 and step_3 and step_8 > 0) else "—"

    lines.extend([
        "## 1. Fine-Tuning Comparison (QLoRA SFT — 1,756 Cases, 2 Epochs)",
        "",
        "| Metric | Llama-3.1-8B | Llama-3.2-3B | Comparison (8B vs. 3B) |",
        "| :--- | ---: | ---: | ---: |",
        f"| Total Parameters | {train_8b.get('all_params', 0):,} | {train_3b.get('all_params', 0):,} | {(train_8b.get('all_params') or 0) / max(1, (train_3b.get('all_params') or 1)):.2f}x size |",
        f"| Trainable LoRA Parameters | {train_8b.get('trainable_params', 0):,} ({train_8b.get('trainable_pct', 0):.2f}%) | {train_3b.get('trainable_params', 0):,} ({train_3b.get('trainable_pct', 0):.2f}%) | {(train_8b.get('trainable_params') or 0) / max(1, (train_3b.get('trainable_params') or 1)):.2f}x params |",
        f"| Saved `final_adapter` Disk Size | {f'{adapter_size_8b:.1f} MB' if adapter_size_8b else '—'} | {f'{adapter_size_3b:.1f} MB' if adapter_size_3b else '—'} | {f'+{adapter_size_8b - adapter_size_3b:.1f} MB' if (adapter_size_8b and adapter_size_3b) else '—'} |",
        f"| Training Runtime | {_fmt_duration(rt8)} | {_fmt_duration(rt3)} | {f'3B {speedup:.2f}x faster' if speedup else '—'} |",
        f"| Throughput (`train_samples_per_second`) | {_fmt_float(samp_8, 3)} | {_fmt_float(samp_3, 3)} | {samp_ratio} |",
        f"| Throughput (`train_steps_per_second`) | {_fmt_float(step_8, 3)} | {_fmt_float(step_3, 3)} | {step_ratio} |",
        f"| Average `train_loss` | {_fmt_float(t8_fin.get('train_loss'))} | {_fmt_float(t3_fin.get('train_loss'))} | {_fmt_signed_float((t8_fin.get('train_loss') or 0) - (t3_fin.get('train_loss') or 0))} |",
        f"| Initial Step Loss (Epoch 0.09) | {_fmt_float(t8_i.get('loss'))} | {_fmt_float(t3_i.get('loss'))} | {_fmt_signed_float((t8_i.get('loss') or 0) - (t3_i.get('loss') or 0))} |",
        f"| Epoch 1 End Loss | {_fmt_float(t8_e1.get('loss'))} | {_fmt_float(t3_e1.get('loss'))} | {_fmt_signed_float((t8_e1.get('loss') or 0) - (t3_e1.get('loss') or 0))} |",
        f"| Epoch 2 End Loss | {_fmt_float(t8_e2.get('loss'))} | {_fmt_float(t3_e2.get('loss'))} | {_fmt_signed_float((t8_e2.get('loss') or 0) - (t3_e2.get('loss') or 0))} |",
        f"| Epoch 2 End Entropy | {_fmt_float(t8_e2.get('entropy'))} | {_fmt_float(t3_e2.get('entropy'))} | {_fmt_signed_float((t8_e2.get('entropy') or 0) - (t3_e2.get('entropy') or 0))} |",
        f"| Initial Token Accuracy | {_fmt_pct(t8_i.get('mean_token_accuracy'))} | {_fmt_pct(t3_i.get('mean_token_accuracy'))} | {_fmt_signed_pct((t8_i.get('mean_token_accuracy') or 0) - (t3_i.get('mean_token_accuracy') or 0))} |",
        f"| Epoch 1 Token Accuracy | {_fmt_pct(t8_e1.get('mean_token_accuracy'))} | {_fmt_pct(t3_e1.get('mean_token_accuracy'))} | {_fmt_signed_pct((t8_e1.get('mean_token_accuracy') or 0) - (t3_e1.get('mean_token_accuracy') or 0))} |",
        f"| Epoch 2 Token Accuracy | {_fmt_pct(t8_e2.get('mean_token_accuracy'))} | {_fmt_pct(t3_e2.get('mean_token_accuracy'))} | {_fmt_signed_pct((t8_e2.get('mean_token_accuracy') or 0) - (t3_e2.get('mean_token_accuracy') or 0))} |",
        f"| Total Completion Tokens Processed | {int(t8_e2.get('num_tokens', 0)):,} | {int(t3_e2.get('num_tokens', 0)):,} | Same dataset |",
        "",
    ])

    # Section 2: Held-out Evaluation (Fine-Tuned 8B vs Fine-Tuned 3B)
    lines.extend([
        "## 2. Held-Out Benchmark Evaluation: Fine-Tuned 8B vs. Fine-Tuned 3B (315 Cases)",
        "",
        "### Track 1: Label-Aware Diagnostic Adjudication",
        "",
        "| Metric | 8B Fine-Tuned | 3B Fine-Tuned | Delta (8B − 3B) |",
        "| :--- | ---: | ---: | ---: |",
    ])
    for metric_name, v8 in c8.get("clinical_metrics", {}).items():
        v3 = c3.get("clinical_metrics", {}).get(metric_name, {})
        val8 = v8.get("fine_tuned")
        val3 = v3.get("fine_tuned")
        diff = (val8 - val3) if (val8 is not None and val3 is not None) else None
        lines.append(f"| {metric_name} | {_fmt_pct(val8)} | {_fmt_pct(val3)} | {_fmt_signed_pct(diff)} |")

    lines.extend([
        "",
        "### Confusion Matrix (Base & Fine-Tuned for Both Models)",
        "",
        "| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Balanced Acc | Macro-F1 |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        _confusion_row("8B Base", b8_lad),
        _confusion_row("**8B Fine-Tuned**", f8_lad),
        _confusion_row("3B Base", b3_lad),
        _confusion_row("**3B Fine-Tuned**", f3_lad),
        "",
        "### Track 2: Semantic Similarity, Open-Diagnosis & Grounding",
        "",
        "| Metric | 8B Fine-Tuned | 3B Fine-Tuned | Delta (8B − 3B) |",
        "| :--- | ---: | ---: | ---: |",
    ])
    for metric_name, v8 in c8.get("semantic_metrics", {}).items():
        v3 = c3.get("semantic_metrics", {}).get(metric_name, {})
        val8 = v8.get("fine_tuned")
        val3 = v3.get("fine_tuned")
        diff = (val8 - val3) if (val8 is not None and val3 is not None) else None
        lines.append(f"| {metric_name} | {_fmt_float(val8)} | {_fmt_float(val3)} | {_fmt_signed_float(diff)} |")

    open_rows = [
        ("Open Diagnosis Precision", "open_diagnosis_precision", True, 4),
        ("Open Diagnosis Recall", "open_diagnosis_recall", True, 4),
        ("Open Diagnosis F1", "open_diagnosis_f1", True, 4),
        ("Open Diagnosis Exact Match Rate", "open_diagnosis_exact_match_rate", True, 4),
        ("Avg Hallucinations per Case", "avg_hallucinations_per_case", False, 2),
        ("Evidence-Grounded Reasoning Rate", "evidence_grounded_reasoning_rate", True, 4),
    ]
    for label, key, is_pct, digits in open_rows:
        val8 = f8_clin.get(key)
        val3 = f3_clin.get(key)
        diff = (val8 - val3) if (val8 is not None and val3 is not None) else None
        if is_pct:
            lines.append(f"| {label} | {_fmt_pct(val8)} | {_fmt_pct(val3)} | {_fmt_signed_pct(diff)} |")
        else:
            lines.append(f"| {label} | {_fmt_float(val8, digits)} | {_fmt_float(val3, digits)} | {_fmt_signed_float(diff, digits)} |")

    lines.extend([
        "",
        "### Track 3: Protocol Adherence & Lexical Overlap (ROUGE)",
        "",
        "| Metric | 8B Fine-Tuned | 3B Fine-Tuned | Delta (8B − 3B) |",
        "| :--- | ---: | ---: | ---: |",
    ])
    for metric_name, v8 in c8.get("protocol_metrics", {}).items():
        v3 = c3.get("protocol_metrics", {}).get(metric_name, {})
        val8 = v8.get("fine_tuned")
        val3 = v3.get("fine_tuned")
        diff = (val8 - val3) if (val8 is not None and val3 is not None) else None
        lines.append(f"| {metric_name} | {_fmt_pct(val8)} | {_fmt_pct(val3)} | {_fmt_signed_pct(diff)} |")
    for metric_name, v8 in c8.get("reasoning_text_deltas", {}).items():
        v3 = c3.get("reasoning_text_deltas", {}).get(metric_name, {})
        val8 = v8.get("fine_tuned")
        val3 = v3.get("fine_tuned")
        diff = (val8 - val3) if (val8 is not None and val3 is not None) else None
        lines.append(f"| {metric_name} | {_fmt_float(val8)} | {_fmt_float(val3)} | {_fmt_signed_float(diff)} |")

    lines.extend([
        "",
        "### Case-Level Transitions (vs. Respective Base Model)",
        "",
        "| Transition | 8B | 3B |",
        "| :--- | ---: | ---: |",
        f"| Fine-Tuned Corrected Base (Wins) | {tr8.get('clinical_improved_count', 0)} ({tr8.get('clinical_improved_count', 0) / 315 * 100:.1f}%) | {tr3.get('clinical_improved_count', 0)} ({tr3.get('clinical_improved_count', 0) / 315 * 100:.1f}%) |",
        f"| Both Base & FT Succeeded | {tr8.get('clinical_retained_count', 0)} ({tr8.get('clinical_retained_count', 0) / 315 * 100:.1f}%) | {tr3.get('clinical_retained_count', 0)} ({tr3.get('clinical_retained_count', 0) / 315 * 100:.1f}%) |",
        f"| Base Succeeded, FT Erred (Regressions) | {tr8.get('clinical_regressed_count', 0)} ({tr8.get('clinical_regressed_count', 0) / 315 * 100:.1f}%) | {tr3.get('clinical_regressed_count', 0)} ({tr3.get('clinical_regressed_count', 0) / 315 * 100:.1f}%) |",
        f"| Both Base & FT Erred | {tr8.get('clinical_both_incorrect_count', 0)} ({tr8.get('clinical_both_incorrect_count', 0) / 315 * 100:.1f}%) | {tr3.get('clinical_both_incorrect_count', 0)} ({tr3.get('clinical_both_incorrect_count', 0) / 315 * 100:.1f}%) |",
        f"| **Net Clinical Gain** | **{tr8.get('net_clinical_gain', 0):+d}** ({tr8.get('net_clinical_gain_pct', 0.0):+.2f}%) | **{tr3.get('net_clinical_gain', 0):+d}** ({tr3.get('net_clinical_gain_pct', 0.0):+.2f}%) |",
        "",
    ])

    # Section 3: Fine-tuning lift comparison (Base -> FT)
    lines.extend([
        "## 3. Fine-Tuning Lift Comparison (Base → Fine-Tuned Delta)",
        "",
        "| Metric | 8B Base | 8B FT | 8B Lift | 3B Base | 3B FT | 3B Lift |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    lift_pct_metrics = [
        ("POSITIVE Sensitivity", b8_lad.get("positive_metrics", {}).get("sensitivity_recall"), f8_lad.get("positive_metrics", {}).get("sensitivity_recall"), b3_lad.get("positive_metrics", {}).get("sensitivity_recall"), f3_lad.get("positive_metrics", {}).get("sensitivity_recall")),
        ("NEGATIVE Specificity", b8_lad.get("negative_metrics", {}).get("specificity_rule_out_accuracy"), f8_lad.get("negative_metrics", {}).get("specificity_rule_out_accuracy"), b3_lad.get("negative_metrics", {}).get("specificity_rule_out_accuracy"), f3_lad.get("negative_metrics", {}).get("specificity_rule_out_accuracy")),
        ("Balanced Accuracy", b8_lad.get("balanced_accuracy"), f8_lad.get("balanced_accuracy"), b3_lad.get("balanced_accuracy"), f3_lad.get("balanced_accuracy")),
        ("Binary Macro-F1", b8_lad.get("macro_f1"), f8_lad.get("macro_f1"), b3_lad.get("macro_f1"), f3_lad.get("macro_f1")),
        ("Clinical Adjudication Success", b8_clin.get("fair_clinical_success_rate"), f8_clin.get("fair_clinical_success_rate"), b3_clin.get("fair_clinical_success_rate"), f3_clin.get("fair_clinical_success_rate")),
        ("Target Disease Header Match", b8.get("protocol_adherence", {}).get("disease_in_header_rate"), f8_prot.get("disease_in_header_rate"), b3.get("protocol_adherence", {}).get("disease_in_header_rate"), f3_prot.get("disease_in_header_rate")),
        ("Open Diagnosis F1", b8_clin.get("open_diagnosis_f1"), f8_clin.get("open_diagnosis_f1"), b3_clin.get("open_diagnosis_f1"), f3_clin.get("open_diagnosis_f1")),
    ]
    for name, b_8, f_8, b_3, f_3 in lift_pct_metrics:
        d8 = (f_8 - b_8) if (b_8 is not None and f_8 is not None) else None
        d3 = (f_3 - b_3) if (b_3 is not None and f_3 is not None) else None
        lines.append(
            f"| {name} | {_fmt_pct(b_8)} | {_fmt_pct(f_8)} | {_fmt_signed_pct(d8)} "
            f"| {_fmt_pct(b_3)} | {_fmt_pct(f_3)} | {_fmt_signed_pct(d3)} |"
        )
    lift_float_metrics = [
        ("BERTScore F1", b8_sem.get("bertscore_f1"), f8_sem.get("bertscore_f1"), b3_sem.get("bertscore_f1"), f3_sem.get("bertscore_f1"), 4),
        ("ROUGE-L Recall", b8_lex.get("mean_rougeL_recall"), f8_lex.get("mean_rougeL_recall"), b3_lex.get("mean_rougeL_recall"), f3_lex.get("mean_rougeL_recall"), 4),
        ("ROUGE-L F1", b8_lex.get("mean_rougeL"), f8_lex.get("mean_rougeL"), b3_lex.get("mean_rougeL"), f3_lex.get("mean_rougeL"), 4),
        ("Avg Hallucinations / Case", b8_clin.get("avg_hallucinations_per_case"), f8_clin.get("avg_hallucinations_per_case"), b3_clin.get("avg_hallucinations_per_case"), f3_clin.get("avg_hallucinations_per_case"), 2),
    ]
    for name, b_8, f_8, b_3, f_3, digits in lift_float_metrics:
        d8 = (f_8 - b_8) if (b_8 is not None and f_8 is not None) else None
        d3 = (f_3 - b_3) if (b_3 is not None and f_3 is not None) else None
        lines.append(
            f"| {name} | {_fmt_float(b_8, digits)} | {_fmt_float(f_8, digits)} | {_fmt_signed_float(d8, digits)} "
            f"| {_fmt_float(b_3, digits)} | {_fmt_float(f_3, digits)} | {_fmt_signed_float(d3, digits)} |"
        )
    lines.append("")

    # Section 4: Per-Disease Breakdown
    pd8_comp = c8.get("per_disease_comparison", {})
    pd3_comp = c3.get("per_disease_comparison", {})
    pd8_ft = f8.get("per_disease_breakdown", {})
    pd3_ft = f3.get("per_disease_breakdown", {})
    all_diseases = sorted(set(pd8_comp.keys()) | set(pd3_comp.keys()))

    lines.extend([
        "## 4. Per-Disease Breakdown (17 Diseases — Fine-Tuned 8B vs. 3B)",
        "",
        "| Disease | N (P/N) | 8B FT Acc | 3B FT Acc | Acc Delta (8B−3B) | 8B Sens / Spec | 3B Sens / Spec | 8B BS-F1 | 3B BS-F1 |",
        "| :--- | :---: | ---: | ---: | ---: | :---: | :---: | ---: | ---: |",
    ])
    wins_8b = wins_3b = ties = 0
    for dis in all_diseases:
        s8 = pd8_comp.get(dis, {})
        s3 = pd3_comp.get(dis, {})
        d8 = pd8_ft.get(dis, {})
        d3 = pd3_ft.get(dis, {})
        acc8 = s8.get("ft_label_acc")
        acc3 = s3.get("ft_label_acc")
        acc_diff = (acc8 - acc3) if (acc8 is not None and acc3 is not None) else None
        if acc_diff is not None:
            if acc_diff > 1e-6:
                wins_8b += 1
            elif acc_diff < -1e-6:
                wins_3b += 1
            else:
                ties += 1
        n_str = f"{s8.get('samples', s3.get('samples', 0))} ({s8.get('positive_samples', s3.get('positive_samples', 0))}/{s8.get('negative_samples', s3.get('negative_samples', 0))})"
        ss8 = f"{_fmt_pct(d8.get('positive_sensitivity'))} / {_fmt_pct(d8.get('negative_specificity'))}"
        ss3 = f"{_fmt_pct(d3.get('positive_sensitivity'))} / {_fmt_pct(d3.get('negative_specificity'))}"
        lines.append(
            f"| {dis} | {n_str} | {_fmt_pct(acc8)} | {_fmt_pct(acc3)} | {_fmt_signed_pct(acc_diff)} "
            f"| {ss8} | {ss3} | {_fmt_float(s8.get('ft_bertscore_f1'))} | {_fmt_float(s3.get('ft_bertscore_f1'))} |"
        )
    lines.append("")

    # Section 5: Key Takeaways
    lines.extend([
        "## 5. Key Takeaways & Trade-Offs",
        "",
        f"- **Disease-Level Head-to-Head:** Out of {len(all_diseases)} diseases, Fine-Tuned 8B outperformed 3B on **{wins_8b}**, 3B outperformed 8B on **{wins_3b}**, and they tied on **{ties}**.",
        f"- **Compute Efficiency vs. Diagnostic Ceiling:** Llama-3.2-3B-Instruct cuts QLoRA training time from **{_fmt_duration(rt8)}** to **{_fmt_duration(rt3)}** and adapter storage by ~35%, while Llama-3.1-8B-Instruct achieves **{_fmt_pct(f8_lad.get('balanced_accuracy'))}** Balanced Accuracy / **{_fmt_pct(f8_lad.get('macro_f1'))}** Macro-F1 vs. 3B's **{_fmt_pct(f3_lad.get('balanced_accuracy'))}** / **{_fmt_pct(f3_lad.get('macro_f1'))}**.",
        f"- **Disease Identification Without Hint:** Under open-ended prompting, Target Disease Header Match reached **{_fmt_pct(f8_prot.get('disease_in_header_rate'))}** (8B FT) vs. **{_fmt_pct(f3_prot.get('disease_in_header_rate'))}** (3B FT).",
        "",
    ])

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Generate 8B vs. 3B QLoRA comparison Markdown report.")
    parser.add_argument("--train_log_8b", type=str, default="/home/koikk/HealthCareAgent/logs/qlora-sft-clinical-3637.out")
    parser.add_argument("--train_log_3b", type=str, default="/home/koikk/HealthCareAgent/logs/qlora-sft-llama32-3b-3705.out")
    parser.add_argument("--adapter_8b", type=str, default="/home/koikk/HealthCareAgent/checkpoints/final_adapter")
    parser.add_argument("--adapter_3b", type=str, default="/home/koikk/HealthCareAgent/checkpoints_llama32_3b/final_adapter")
    parser.add_argument("--eval_summary_8b", type=str, default="/home/koikk/HealthCareAgent/eval_results/comparison_summary.json")
    parser.add_argument("--eval_summary_3b", type=str, default="/home/koikk/HealthCareAgent/eval_results_llama32_3b/comparison_summary.json")
    parser.add_argument("--eval_log_8b", type=str, default=None)
    parser.add_argument("--eval_log_3b", type=str, default="/home/koikk/HealthCareAgent/logs/qlora-eval-llama32-3b-3706.out")
    parser.add_argument("--report_path", type=str, default="/home/koikk/HealthCareAgent/output/model_comparison_8b_vs_3b.md")
    args = parser.parse_args()

    eval_log_8b_path = args.eval_log_8b or _find_latest_eval_log_8b()

    train_8b = parse_training_log(args.train_log_8b)
    train_3b = parse_training_log(args.train_log_3b)
    adapter_size_8b = get_dir_size_mb(args.adapter_8b)
    adapter_size_3b = get_dir_size_mb(args.adapter_3b)
    eval_8b = _load_json(args.eval_summary_8b)
    eval_3b = _load_json(args.eval_summary_3b)
    eval_log_8b = parse_eval_log(eval_log_8b_path)
    eval_log_3b = parse_eval_log(args.eval_log_3b)

    md_text = render_model_comparison_markdown(
        train_8b=train_8b,
        train_3b=train_3b,
        adapter_size_8b=adapter_size_8b,
        adapter_size_3b=adapter_size_3b,
        eval_8b=eval_8b,
        eval_3b=eval_3b,
        eval_log_8b=eval_log_8b,
        eval_log_3b=eval_log_3b,
        adapter_8b_path=args.adapter_8b,
        adapter_3b_path=args.adapter_3b,
    )

    out_dir = os.path.dirname(os.path.abspath(args.report_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.report_path, "w", encoding="utf-8") as f:
        f.write(md_text)

    print(f"[SUCCESS] 8B vs. 3B comparison report written to: {args.report_path}")


if __name__ == "__main__":
    main()
