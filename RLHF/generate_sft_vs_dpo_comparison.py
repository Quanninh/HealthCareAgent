"""Generates a Markdown report comparing 8B Base -> Baseline 8B SFT -> SFT + DPO."""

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


def _fmt_size_mb(size_mb: Optional[float]) -> str:
    if size_mb is None:
        return "—"
    return f"{size_mb:.1f} MB"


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


def _load_json(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _load_jsonl(path: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _find_latest_dpo_log(logs_dir: str = "/home/koikk/HealthCareAgent/logs") -> Optional[str]:
    candidates = glob.glob(os.path.join(logs_dir, "qlora-dpo-clinical-*.out"))
    if not candidates:
        return None
    candidates.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return candidates[0]


def parse_dpo_log(log_path: Optional[str]) -> Dict[str, Any]:
    """Parse Slurm stdout from RLHF/train_dpo.py for config, pair counts, and DPO/eval metrics."""
    info: Dict[str, Any] = {
        "log_path": log_path,
        "job_id": None,
        "base_model": None,
        "sft_adapter": None,
        "train_file": None,
        "val_file": None,
        "candidate_hint": None,
        "dpo_config": None,
        "batch_lengths": None,
        "gpu": None,
        "trainable_params": None,
        "all_params": None,
        "trainable_pct": None,
        "train_pairs": None,
        "val_pairs": None,
        "step_metrics": [],
        "eval_metrics": [],
        "final_summary": {},
        "final_step": {},
        "best_eval_step": {},
    }
    if not log_path or not os.path.isfile(log_path):
        return info

    with open(log_path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if line.startswith("Slurm Job ID:"):
                info["job_id"] = line.split(":", 1)[1].strip()
            elif line.startswith("Base Model:"):
                info["base_model"] = line.split(":", 1)[1].strip()
            elif line.startswith("SFT Adapter:"):
                info["sft_adapter"] = line.split(":", 1)[1].strip()
            elif line.startswith("Train File:"):
                info["train_file"] = line.split(":", 1)[1].strip()
            elif line.startswith("Val File:"):
                info["val_file"] = line.split(":", 1)[1].strip()
            elif line.startswith("Candidate Hint:"):
                info["candidate_hint"] = line.split(":", 1)[1].strip()
            elif line.startswith("DPO Config:"):
                info["dpo_config"] = line.split(":", 1)[1].strip()
            elif line.startswith("Batch / Lengths:"):
                info["batch_lengths"] = line.split(":", 1)[1].strip()
            elif line.startswith("GPU 0:"):
                info["gpu"] = line.split(":", 1)[1].strip()
            elif line.startswith("Loaded train_dpo:"):
                m_tr = re.search(r"train_dpo:\s*(\d+)\s*pairs", line)
                m_va = re.search(r"val_dpo:\s*(\d+)\s*pairs", line)
                if m_tr:
                    info["train_pairs"] = int(m_tr.group(1))
                if m_va:
                    info["val_pairs"] = int(m_va.group(1))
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
                elif "eval_loss" in parsed:
                    info["eval_metrics"].append(parsed)
                elif "loss" in parsed:
                    info["step_metrics"].append(parsed)

    if info["step_metrics"]:
        info["final_step"] = info["step_metrics"][-1]
    if info["eval_metrics"]:
        info["best_eval_step"] = min(
            info["eval_metrics"], key=lambda d: d.get("eval_loss", float("inf"))
        )
    return info


def _count_transitions(
    ref_map: Dict[str, Dict[str, Any]],
    new_records: List[Dict[str, Any]],
    ref_key_fn,
) -> Dict[str, Any]:
    wins = 0
    retained = 0
    regressions = 0
    reg_fp = 0
    reg_fn = 0
    both_erred = 0
    missing = 0

    for rec in new_records:
        pid = rec.get("pair_id")
        if pid not in ref_map:
            missing += 1
            continue
        ref_row = ref_map[pid]
        ref_ok = bool(ref_key_fn(ref_row))
        new_ok = bool((rec.get("parsed") or {}).get("fair_clinical_success"))
        gt_label = (rec.get("clinical_label") or ref_row.get("clinical_label") or "").upper()

        if (not ref_ok) and new_ok:
            wins += 1
        elif ref_ok and new_ok:
            retained += 1
        elif ref_ok and (not new_ok):
            regressions += 1
            if gt_label == "NEGATIVE":
                reg_fp += 1
            elif gt_label == "POSITIVE":
                reg_fn += 1
        else:
            both_erred += 1

    total = wins + retained + regressions + both_erred
    net_gain = wins - regressions
    net_gain_pct = (net_gain / total * 100.0) if total > 0 else 0.0
    return {
        "total": total,
        "missing": missing,
        "wins": wins,
        "retained": retained,
        "regressions": regressions,
        "reg_fp": reg_fp,
        "reg_fn": reg_fn,
        "both_erred": both_erred,
        "net_gain": net_gain,
        "net_gain_pct": net_gain_pct,
    }


def compute_sft_vs_base_transitions(
    sft_comp_summary: Dict[str, Any],
    base_cases: List[Dict[str, Any]],
) -> Dict[str, Any]:
    ct = (sft_comp_summary.get("comparison") or {}).get("case_transitions") or {}
    reg_fp = 0
    reg_fn = 0
    for c in base_cases:
        if c.get("clinical_transition") == "CLINICAL_REGRESSED":
            gt_label = (c.get("clinical_label") or "").upper()
            if gt_label == "NEGATIVE":
                reg_fp += 1
            elif gt_label == "POSITIVE":
                reg_fn += 1
    wins = int(ct.get("clinical_improved_count", 0))
    retained = int(ct.get("clinical_retained_count", 0))
    regressions = int(ct.get("clinical_regressed_count", 0))
    both_erred = int(ct.get("clinical_both_incorrect_count", 0))
    net_gain = int(ct.get("net_clinical_gain", wins - regressions))
    total = wins + retained + regressions + both_erred
    net_gain_pct = float(ct.get("net_clinical_gain_pct", (net_gain / total * 100.0) if total > 0 else 0.0))
    return {
        "total": total,
        "missing": 0,
        "wins": wins,
        "retained": retained,
        "regressions": regressions,
        "reg_fp": reg_fp,
        "reg_fn": reg_fn,
        "both_erred": both_erred,
        "net_gain": net_gain,
        "net_gain_pct": net_gain_pct,
    }


def _confusion_row(label: str, lad: Dict[str, Any]) -> str:
    pos = lad.get("positive_metrics") or {}
    neg = lad.get("negative_metrics") or {}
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


def _d_pct(val: Optional[float], ref: Optional[float]) -> str:
    if val is None or ref is None:
        return "—"
    return _fmt_signed_pct(val - ref)


def _d_flt(val: Optional[float], ref: Optional[float], digits: int = 4) -> str:
    if val is None or ref is None:
        return "—"
    return _fmt_signed_float(val - ref, digits)


def _check_mark(passed: bool) -> str:
    return "[x]" if passed else "[ ]"


def render_report(
    dpo_log: Dict[str, Any],
    sft_adapter: str,
    dpo_adapter: str,
    sft_size_mb: Optional[float],
    dpo_size_mb: Optional[float],
    m_base: Dict[str, Any],
    m_sft: Dict[str, Any],
    m_dpo: Dict[str, Any],
    trans_sft_vs_base: Dict[str, Any],
    trans_dpo_vs_base: Dict[str, Any],
    trans_dpo_vs_sft: Dict[str, Any],
    sft_meta: Dict[str, Any],
) -> str:
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    lad_bm = m_base.get("label_aware_diagnostics") or {}
    lad_s = m_sft.get("label_aware_diagnostics") or {}
    lad_d = m_dpo.get("label_aware_diagnostics") or {}

    sem_bm = m_base.get("semantic_evaluation") or {}
    sem_s = m_sft.get("semantic_evaluation") or {}
    sem_d = m_dpo.get("semantic_evaluation") or {}

    clin_bm = m_base.get("clinical_semantic_evaluation") or {}
    clin_s = m_sft.get("clinical_semantic_evaluation") or {}
    clin_d = m_dpo.get("clinical_semantic_evaluation") or {}

    prot_bm = m_base.get("protocol_adherence") or {}
    prot_s = m_sft.get("protocol_adherence") or {}
    prot_d = m_dpo.get("protocol_adherence") or {}

    lex_bm = m_base.get("lexical_overlap") or {}
    lex_s = m_sft.get("lexical_overlap") or {}
    lex_d = m_dpo.get("lexical_overlap") or {}

    total_n = m_sft.get("total_evaluated", 315)
    pos_n = (m_sft.get("label_distribution") or {}).get("positive_cases", 0)
    neg_n = (m_sft.get("label_distribution") or {}).get("negative_cases", 0)

    # Key scalar values for checklist
    sft_spec = (lad_s.get("negative_metrics") or {}).get("specificity_rule_out_accuracy")
    dpo_spec = (lad_d.get("negative_metrics") or {}).get("specificity_rule_out_accuracy")
    bm_spec = (lad_bm.get("negative_metrics") or {}).get("specificity_rule_out_accuracy")

    sft_sens = (lad_s.get("positive_metrics") or {}).get("sensitivity_recall")
    dpo_sens = (lad_d.get("positive_metrics") or {}).get("sensitivity_recall")
    bm_sens = (lad_bm.get("positive_metrics") or {}).get("sensitivity_recall")

    sft_bacc = lad_s.get("balanced_accuracy")
    dpo_bacc = lad_d.get("balanced_accuracy")
    bm_bacc = lad_bm.get("balanced_accuracy")

    sft_f1 = lad_s.get("macro_f1")
    dpo_f1 = lad_d.get("macro_f1")
    bm_f1 = lad_bm.get("macro_f1")

    sft_gnd = sem_s.get("presentation_grounding_score")
    dpo_gnd = sem_d.get("presentation_grounding_score")
    bm_gnd = sem_bm.get("presentation_grounding_score")

    dpo_fmt = prot_d.get("three_part_format_rate")

    chk_spec = (dpo_spec is not None and sft_spec is not None and dpo_spec > sft_spec)
    chk_sens = (dpo_sens is not None and dpo_sens >= 0.90)
    chk_bacc = (dpo_bacc is not None and sft_bacc is not None and dpo_bacc > sft_bacc)
    chk_f1 = (dpo_f1 is not None and sft_f1 is not None and dpo_f1 > sft_f1)
    chk_gnd = (dpo_gnd is not None and sft_gnd is not None and dpo_gnd > sft_gnd)
    chk_fmt = (dpo_fmt is not None and dpo_fmt >= 0.9999)

    passed_count = sum([chk_spec, chk_sens, chk_bacc, chk_f1, chk_gnd, chk_fmt])

    # DPO training summary fields
    fs = dpo_log.get("final_summary") or {}
    fst = dpo_log.get("final_step") or {}
    bst = dpo_log.get("best_eval_step") or {}
    best_el = bst.get("eval_loss")

    dpo_job_str = f"Job `{dpo_log['job_id']}`" if dpo_log.get("job_id") else "—"
    if dpo_log.get("trainable_params") is not None:
        params_str = f"{dpo_log['trainable_params']:,} / {dpo_log['all_params']:,} ({dpo_log['trainable_pct']:.4f}%)"
    else:
        params_str = "—"

    val_rows: List[str] = []
    for st in dpo_log.get("eval_metrics") or []:
        ep = st.get("epoch")
        el = st.get("eval_loss")
        ep_str = f"{ep:.3f}" if ep is not None else "—"
        marker = " ⭐ *(best)*" if (best_el is not None and el is not None and abs(el - best_el) < 1e-6) else ""
        val_rows.append(
            f"| {ep_str} "
            f"| {_fmt_float(el, 4)}{marker} "
            f"| {_fmt_float(st.get('eval_rewards/margins'), 4)} "
            f"| {_fmt_pct(st.get('eval_rewards/accuracies'))} "
            f"| {_fmt_float(st.get('eval_logps/chosen'), 2)} "
            f"| {_fmt_float(st.get('eval_logps/rejected'), 2)} |"
        )
    if not val_rows:
        val_rows = ["| — | — | — | — | — | — |"]

    def _reg_str(tr: Dict[str, Any]) -> str:
        return f"{tr['regressions']} ({tr['reg_fp']} FP / {tr['reg_fn']} FN)"

    def _net_str(tr: Dict[str, Any]) -> str:
        sign = "+" if tr["net_gain"] >= 0 else ""
        return f"{sign}{tr['net_gain']} ({sign}{tr['net_gain_pct']:.2f}%)"

    # Per-disease breakdown
    pd_bm = m_base.get("per_disease_breakdown") or {}
    pd_s = m_sft.get("per_disease_breakdown") or {}
    pd_d = m_dpo.get("per_disease_breakdown") or {}
    all_diseases = sorted(set(pd_bm) | set(pd_s) | set(pd_d))

    disease_rows: List[str] = []
    improved_dis = 0
    regressed_dis = 0
    tied_dis = 0
    for dis in all_diseases:
        ref_e = pd_s.get(dis) or pd_d.get(dis) or pd_bm.get(dis) or {}
        n_tot = ref_e.get("total_samples", 0)
        n_p = ref_e.get("positive_samples", 0)
        n_neg = ref_e.get("negative_samples", 0)

        s_e = pd_s.get(dis) or {}
        d_e = pd_d.get(dis) or {}
        bm_acc = _fmt_pct((pd_bm.get(dis) or {}).get("label_accuracy"))

        s_cell = (
            f"{_fmt_pct(s_e.get('label_accuracy'))} "
            f"({_fmt_pct(s_e.get('positive_sensitivity'))} / {_fmt_pct(s_e.get('negative_specificity'))})"
            if s_e else "—"
        )
        d_cell = (
            f"{_fmt_pct(d_e.get('label_accuracy'))} "
            f"({_fmt_pct(d_e.get('positive_sensitivity'))} / {_fmt_pct(d_e.get('negative_specificity'))})"
            if d_e else "—"
        )
        s_acc = s_e.get("label_accuracy")
        d_acc = d_e.get("label_accuracy")
        if s_acc is not None and d_acc is not None:
            diff = d_acc - s_acc
            if diff > 1e-6:
                improved_dis += 1
            elif diff < -1e-6:
                regressed_dis += 1
            else:
                tied_dis += 1
            delta_cell = _fmt_signed_pct(diff)
        else:
            delta_cell = "—"

        disease_rows.append(
            f"| {dis} | {n_tot} ({n_p}/{n_neg}) | {bm_acc} | {s_cell} | {d_cell} | {delta_cell} |"
        )

    # Recommendation synthesis
    dpo_beats_sft = (
        dpo_f1 is not None and sft_f1 is not None
        and dpo_bacc is not None and sft_bacc is not None
        and (dpo_f1 > sft_f1 or (abs(dpo_f1 - sft_f1) < 1e-6 and dpo_bacc > sft_bacc))
    )
    winner_name = "SFT + DPO" if dpo_beats_sft else "SFT (Baseline 8B)"
    next_step = (
        "Promote **`SFT + DPO`** (`final_dpo_adapter`) as the new best 8B checkpoint. Consider sweeping `beta` (`0.05`–`0.2`) or `rpo_alpha` (`0.25`–`1.0`) to push specificity and grounding further."
        if dpo_beats_sft
        else "Keep **`SFT (Baseline 8B)`** (`checkpoints/final_adapter`) as the active checkpoint for now. Inspect `rewards/margins`, `logps/chosen`, and the per-disease regressions below to tune `beta`, `learning_rate`, or `rpo_alpha` (or explore GRPO with explicit FP penalties)."
    )

    bs_backend_bm = sem_bm.get("bertscore_backend", "—")
    bs_backend_s = sem_s.get("bertscore_backend", "—")
    bs_backend_d = sem_d.get("bertscore_backend", "—")

    lines = [
        "# Post-SFT QLoRA DPO Evaluation Report (8B Base → SFT → SFT + DPO)",
        "",
        f"*Generated: {now_utc}*",
        "",
        f"> **Evaluation Parity:** All three models share `meta-llama/Llama-3.1-8B-Instruct`, held-out benchmark `dataset/test_benchmark.jsonl` (**N = {total_n}**, {pos_n} POSITIVE / {neg_n} NEGATIVE), prompt mode (`--no_candidate_hint`), decoding (`temperature=0.0`, `max_new_tokens=512`), and 8B Base / SFT baseline from Job `3710` ({sft_meta.get('timestamp_utc', '—')}).",
        "",
        "## Executive Summary & DPO Acceptance Checklist",
        "",
        f"- **Current Best Overall:** **{winner_name}** — Macro-F1 **{_fmt_pct(dpo_f1)}** ({_d_pct(dpo_f1, sft_f1)} vs. SFT, {_d_pct(dpo_f1, bm_f1)} vs. Base), Balanced Accuracy **{_fmt_pct(dpo_bacc)}** ({_d_pct(dpo_bacc, sft_bacc)} vs. SFT, {_d_pct(dpo_bacc, bm_bacc)} vs. Base).",
        f"- **Acceptance Checks Passed:** **{passed_count} / 6**",
        f"  - {_check_mark(chk_spec)} **NEGATIVE Specificity > SFT ({_fmt_pct(sft_spec)}):** {_fmt_pct(dpo_spec)} ({_d_pct(dpo_spec, sft_spec)})",
        f"  - {_check_mark(chk_sens)} **POSITIVE Sensitivity >= 90.00%:** {_fmt_pct(dpo_sens)} ({_d_pct(dpo_sens, sft_sens)} vs. SFT)",
        f"  - {_check_mark(chk_bacc)} **Balanced Accuracy > SFT ({_fmt_pct(sft_bacc)}):** {_fmt_pct(dpo_bacc)} ({_d_pct(dpo_bacc, sft_bacc)})",
        f"  - {_check_mark(chk_f1)} **Binary Macro-F1 > SFT ({_fmt_pct(sft_f1)}):** {_fmt_pct(dpo_f1)} ({_d_pct(dpo_f1, sft_f1)})",
        f"  - {_check_mark(chk_gnd)} **Presentation Grounding > SFT ({_fmt_float(sft_gnd)}):** {_fmt_float(dpo_gnd)} ({_d_flt(dpo_gnd, sft_gnd)})",
        f"  - {_check_mark(chk_fmt)} **3-Part Format Compliance = 100.00%:** {_fmt_pct(dpo_fmt)}",
        "",
        "## 1. DPO Training & Validation Diagnostics",
        "",
        "| Field | Value |",
        "| :--- | :--- |",
        f"| **DPO Training Job** | {dpo_job_str} |",
        f"| **SFT Starting Adapter** | `{sft_adapter}` ({_fmt_size_mb(sft_size_mb)}) |",
        f"| **DPO Output Adapter** | `{dpo_adapter}` ({_fmt_size_mb(dpo_size_mb)}) |",
        f"| **Train / Val Preference Pairs** | {dpo_log.get('train_pairs') or '—'} / {dpo_log.get('val_pairs') or '—'} |",
        f"| **Candidate Hint** | `{dpo_log.get('candidate_hint') or '—'}` |",
        f"| **DPO Config** | `{dpo_log.get('dpo_config') or '—'}` |",
        f"| **Batch / Lengths** | `{dpo_log.get('batch_lengths') or '—'}` |",
        f"| **Trainable / Total Params** | {params_str} |",
        f"| **Training Runtime** | {_fmt_duration(fs.get('train_runtime'))} |",
        f"| **Avg / Final Train Loss** | {_fmt_float(fs.get('train_loss'))} / {_fmt_float(fst.get('loss'))} |",
        f"| **Final Train `rewards/margins`** | {_fmt_float(fst.get('rewards/margins'))} |",
        f"| **Final Train `rewards/accuracies`** | {_fmt_pct(fst.get('rewards/accuracies'))} |",
        f"| **Best Val `eval_loss`** | {_fmt_float(bst.get('eval_loss'))} |",
        f"| **Best Val `eval_rewards/margins`** | {_fmt_float(bst.get('eval_rewards/margins'))} |",
        f"| **Best Val `eval_rewards/accuracies`** | {_fmt_pct(bst.get('eval_rewards/accuracies'))} |",
        "",
        "### Validation Progression (`dataset/val_dpo.jsonl`)",
        "",
        "| Epoch | `eval_loss` | `eval_rewards/margins` | `eval_rewards/accuracies` | `eval_logps/chosen` | `eval_logps/rejected` |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
        *val_rows,
        "",
        "## 2. Held-Out Benchmark Comparison (8B Base → SFT → SFT + DPO)",
        "",
        "### Track 1 — Label-Aware Diagnostic Adjudication",
        "",
        "| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |",
        "| :--- | ---: | ---: | ---: | ---: | ---: |",
        f"| **Balanced Accuracy** | {_fmt_pct(bm_bacc)} | {_fmt_pct(sft_bacc)} | {_fmt_pct(dpo_bacc)} | {_d_pct(dpo_bacc, sft_bacc)} | {_d_pct(dpo_bacc, bm_bacc)} |",
        f"| **Macro-F1** | {_fmt_pct(bm_f1)} | {_fmt_pct(sft_f1)} | {_fmt_pct(dpo_f1)} | {_d_pct(dpo_f1, sft_f1)} | {_d_pct(dpo_f1, bm_f1)} |",
        f"| **Overall Label Accuracy** | {_fmt_pct(lad_bm.get('overall_label_accuracy'))} | {_fmt_pct(lad_s.get('overall_label_accuracy'))} | {_fmt_pct(lad_d.get('overall_label_accuracy'))} | {_d_pct(lad_d.get('overall_label_accuracy'), lad_s.get('overall_label_accuracy'))} | {_d_pct(lad_d.get('overall_label_accuracy'), lad_bm.get('overall_label_accuracy'))} |",
        f"| **POSITIVE Sensitivity / Recall** | {_fmt_pct(bm_sens)} | {_fmt_pct(sft_sens)} | {_fmt_pct(dpo_sens)} | {_d_pct(dpo_sens, sft_sens)} | {_d_pct(dpo_sens, bm_sens)} |",
        f"| **NEGATIVE Specificity (Rule-Out)** | {_fmt_pct(bm_spec)} | {_fmt_pct(sft_spec)} | {_fmt_pct(dpo_spec)} | {_d_pct(dpo_spec, sft_spec)} | {_d_pct(dpo_spec, bm_spec)} |",
        f"| **POSITIVE F1** | {_fmt_pct((lad_bm.get('positive_metrics') or {}).get('f1'))} | {_fmt_pct((lad_s.get('positive_metrics') or {}).get('f1'))} | {_fmt_pct((lad_d.get('positive_metrics') or {}).get('f1'))} | {_d_pct((lad_d.get('positive_metrics') or {}).get('f1'), (lad_s.get('positive_metrics') or {}).get('f1'))} | {_d_pct((lad_d.get('positive_metrics') or {}).get('f1'), (lad_bm.get('positive_metrics') or {}).get('f1'))} |",
        f"| **NEGATIVE F1** | {_fmt_pct((lad_bm.get('negative_metrics') or {}).get('f1'))} | {_fmt_pct((lad_s.get('negative_metrics') or {}).get('f1'))} | {_fmt_pct((lad_d.get('negative_metrics') or {}).get('f1'))} | {_d_pct((lad_d.get('negative_metrics') or {}).get('f1'), (lad_s.get('negative_metrics') or {}).get('f1'))} | {_d_pct((lad_d.get('negative_metrics') or {}).get('f1'), (lad_bm.get('negative_metrics') or {}).get('f1'))} |",
        f"| **Clinical Success Rate** | {_fmt_pct(clin_bm.get('fair_clinical_success_rate'))} | {_fmt_pct(clin_s.get('fair_clinical_success_rate'))} | {_fmt_pct(clin_d.get('fair_clinical_success_rate'))} | {_d_pct(clin_d.get('fair_clinical_success_rate'), clin_s.get('fair_clinical_success_rate'))} | {_d_pct(clin_d.get('fair_clinical_success_rate'), clin_bm.get('fair_clinical_success_rate'))} |",
        "",
        "### Confusion Matrix (3 Models)",
        "",
        "| Model | TP | FN | TN | FP | Sensitivity | Specificity | PPV | NPV | Bal. Acc | Macro-F1 |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        _confusion_row("8B Base", lad_bm),
        _confusion_row("SFT (Baseline 8B)", lad_s),
        _confusion_row("SFT + DPO", lad_d),
        "",
        "### Case-Level Transitions",
        "",
        "| Outcome | SFT vs. 8B Base | SFT + DPO vs. 8B Base | SFT + DPO vs. SFT |",
        "| :--- | ---: | ---: | ---: |",
        f"| **Clinical Wins (Ref ✗ → New ✓)** | {trans_sft_vs_base['wins']} | {trans_dpo_vs_base['wins']} | {trans_dpo_vs_sft['wins']} |",
        f"| **Retained (Ref ✓ → New ✓)** | {trans_sft_vs_base['retained']} | {trans_dpo_vs_base['retained']} | {trans_dpo_vs_sft['retained']} |",
        f"| **Regressions (Ref ✓ → New ✗)** | {_reg_str(trans_sft_vs_base)} | {_reg_str(trans_dpo_vs_base)} | {_reg_str(trans_dpo_vs_sft)} |",
        f"| **Both Erred (Ref ✗ → New ✗)** | {trans_sft_vs_base['both_erred']} | {trans_dpo_vs_base['both_erred']} | {trans_dpo_vs_sft['both_erred']} |",
        f"| **Net Clinical Gain (Wins − Reg.)** | {_net_str(trans_sft_vs_base)} | {_net_str(trans_dpo_vs_base)} | {_net_str(trans_dpo_vs_sft)} |",
        "",
        "### Track 2 — Semantic Similarity & Open-Diagnosis Metrics",
        "",
        "| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |",
        "| :--- | ---: | ---: | ---: | ---: | ---: |",
        f"| **BERTScore Recall (Primary)** | {_fmt_float(sem_bm.get('bertscore_recall'))} | {_fmt_float(sem_s.get('bertscore_recall'))} | {_fmt_float(sem_d.get('bertscore_recall'))} | {_d_flt(sem_d.get('bertscore_recall'), sem_s.get('bertscore_recall'))} | {_d_flt(sem_d.get('bertscore_recall'), sem_bm.get('bertscore_recall'))} |",
        f"| **BERTScore F1** | {_fmt_float(sem_bm.get('bertscore_f1'))} | {_fmt_float(sem_s.get('bertscore_f1'))} | {_fmt_float(sem_d.get('bertscore_f1'))} | {_d_flt(sem_d.get('bertscore_f1'), sem_s.get('bertscore_f1'))} | {_d_flt(sem_d.get('bertscore_f1'), sem_bm.get('bertscore_f1'))} |",
        f"| **BERTScore Precision** | {_fmt_float(sem_bm.get('bertscore_precision'))} | {_fmt_float(sem_s.get('bertscore_precision'))} | {_fmt_float(sem_d.get('bertscore_precision'))} | {_d_flt(sem_d.get('bertscore_precision'), sem_s.get('bertscore_precision'))} | {_d_flt(sem_d.get('bertscore_precision'), sem_bm.get('bertscore_precision'))} |",
        f"| **Presentation Grounding** | {_fmt_float(bm_gnd)} | {_fmt_float(sft_gnd)} | {_fmt_float(dpo_gnd)} | {_d_flt(dpo_gnd, sft_gnd)} | {_d_flt(dpo_gnd, bm_gnd)} |",
        f"| **Open-Diagnosis Precision** | {_fmt_float(clin_bm.get('open_diagnosis_precision'))} | {_fmt_float(clin_s.get('open_diagnosis_precision'))} | {_fmt_float(clin_d.get('open_diagnosis_precision'))} | {_d_flt(clin_d.get('open_diagnosis_precision'), clin_s.get('open_diagnosis_precision'))} | {_d_flt(clin_d.get('open_diagnosis_precision'), clin_bm.get('open_diagnosis_precision'))} |",
        f"| **Open-Diagnosis Recall** | {_fmt_float(clin_bm.get('open_diagnosis_recall'))} | {_fmt_float(clin_s.get('open_diagnosis_recall'))} | {_fmt_float(clin_d.get('open_diagnosis_recall'))} | {_d_flt(clin_d.get('open_diagnosis_recall'), clin_s.get('open_diagnosis_recall'))} | {_d_flt(clin_d.get('open_diagnosis_recall'), clin_bm.get('open_diagnosis_recall'))} |",
        f"| **Open-Diagnosis F1** | {_fmt_float(clin_bm.get('open_diagnosis_f1'))} | {_fmt_float(clin_s.get('open_diagnosis_f1'))} | {_fmt_float(clin_d.get('open_diagnosis_f1'))} | {_d_flt(clin_d.get('open_diagnosis_f1'), clin_s.get('open_diagnosis_f1'))} | {_d_flt(clin_d.get('open_diagnosis_f1'), clin_bm.get('open_diagnosis_f1'))} |",
        f"| **Open-Diagnosis Exact Match** | {_fmt_pct(clin_bm.get('open_diagnosis_exact_match_rate'))} | {_fmt_pct(clin_s.get('open_diagnosis_exact_match_rate'))} | {_fmt_pct(clin_d.get('open_diagnosis_exact_match_rate'))} | {_d_pct(clin_d.get('open_diagnosis_exact_match_rate'), clin_s.get('open_diagnosis_exact_match_rate'))} | {_d_pct(clin_d.get('open_diagnosis_exact_match_rate'), clin_bm.get('open_diagnosis_exact_match_rate'))} |",
        f"| **Avg Hallucinations / Case** | {_fmt_float(clin_bm.get('avg_hallucinations_per_case'), 2)} | {_fmt_float(clin_s.get('avg_hallucinations_per_case'), 2)} | {_fmt_float(clin_d.get('avg_hallucinations_per_case'), 2)} | {_d_flt(clin_d.get('avg_hallucinations_per_case'), clin_s.get('avg_hallucinations_per_case'), 2)} | {_d_flt(clin_d.get('avg_hallucinations_per_case'), clin_bm.get('avg_hallucinations_per_case'), 2)} |",
        f"| **BERTScore Backend** | `{bs_backend_bm}` | `{bs_backend_s}` | `{bs_backend_d}` | — | — |",
        "",
        "### Track 3 — Protocol Adherence & Lexical Overlap (ROUGE)",
        "",
        "| Metric | 8B Base | SFT (Baseline 8B) | SFT + DPO | Δ (DPO vs. SFT) | Δ (DPO vs. Base) |",
        "| :--- | ---: | ---: | ---: | ---: | ---: |",
        f"| **3-Part Structure Compliance** | {_fmt_pct(prot_bm.get('three_part_format_rate'))} | {_fmt_pct(prot_s.get('three_part_format_rate'))} | {_fmt_pct(dpo_fmt)} | {_d_pct(dpo_fmt, prot_s.get('three_part_format_rate'))} | {_d_pct(dpo_fmt, prot_bm.get('three_part_format_rate'))} |",
        f"| **Target Disease Header Match** | {_fmt_pct(prot_bm.get('disease_in_header_rate'))} | {_fmt_pct(prot_s.get('disease_in_header_rate'))} | {_fmt_pct(prot_d.get('disease_in_header_rate'))} | {_d_pct(prot_d.get('disease_in_header_rate'), prot_s.get('disease_in_header_rate'))} | {_d_pct(prot_d.get('disease_in_header_rate'), prot_bm.get('disease_in_header_rate'))} |",
        f"| **Etiologic Subtype Mention** | {_fmt_pct(prot_bm.get('subtype_identification_rate'))} | {_fmt_pct(prot_s.get('subtype_identification_rate'))} | {_fmt_pct(prot_d.get('subtype_identification_rate'))} | {_d_pct(prot_d.get('subtype_identification_rate'), prot_s.get('subtype_identification_rate'))} | {_d_pct(prot_d.get('subtype_identification_rate'), prot_bm.get('subtype_identification_rate'))} |",
        f"| **Joint 3-Part + Label Success** | {_fmt_pct(prot_bm.get('format_and_label_success_rate'))} | {_fmt_pct(prot_s.get('format_and_label_success_rate'))} | {_fmt_pct(prot_d.get('format_and_label_success_rate'))} | {_d_pct(prot_d.get('format_and_label_success_rate'), prot_s.get('format_and_label_success_rate'))} | {_d_pct(prot_d.get('format_and_label_success_rate'), prot_bm.get('format_and_label_success_rate'))} |",
        f"| **ROUGE-L Recall** | {_fmt_float(lex_bm.get('mean_rougeL_recall'))} | {_fmt_float(lex_s.get('mean_rougeL_recall'))} | {_fmt_float(lex_d.get('mean_rougeL_recall'))} | {_d_flt(lex_d.get('mean_rougeL_recall'), lex_s.get('mean_rougeL_recall'))} | {_d_flt(lex_d.get('mean_rougeL_recall'), lex_bm.get('mean_rougeL_recall'))} |",
        f"| **ROUGE-L F1** | {_fmt_float(lex_bm.get('mean_rougeL'))} | {_fmt_float(lex_s.get('mean_rougeL'))} | {_fmt_float(lex_d.get('mean_rougeL'))} | {_d_flt(lex_d.get('mean_rougeL'), lex_s.get('mean_rougeL'))} | {_d_flt(lex_d.get('mean_rougeL'), lex_bm.get('mean_rougeL'))} |",
        f"| **ROUGE-1 F1** | {_fmt_float(lex_bm.get('mean_rouge1'))} | {_fmt_float(lex_s.get('mean_rouge1'))} | {_fmt_float(lex_d.get('mean_rouge1'))} | {_d_flt(lex_d.get('mean_rouge1'), lex_s.get('mean_rouge1'))} | {_d_flt(lex_d.get('mean_rouge1'), lex_bm.get('mean_rouge1'))} |",
        f"| **ROUGE-2 F1** | {_fmt_float(lex_bm.get('mean_rouge2'))} | {_fmt_float(lex_s.get('mean_rouge2'))} | {_fmt_float(lex_d.get('mean_rouge2'))} | {_d_flt(lex_d.get('mean_rouge2'), lex_s.get('mean_rouge2'))} | {_d_flt(lex_d.get('mean_rouge2'), lex_bm.get('mean_rouge2'))} |",
        "",
        "## 3. Per-Disease Breakdown Across All 17 Diseases",
        "",
        "*Cells for SFT and SFT + DPO show `Label Acc (Sensitivity / Specificity)`.*",
        "",
        "| Disease | N (P/N) | 8B Base Acc | SFT (Baseline 8B) | SFT + DPO | Δ Acc (DPO vs. SFT) |",
        "| :--- | :---: | ---: | :---: | :---: | ---: |",
        *disease_rows,
        "",
        f"*Disease-level accuracy vs. SFT across {len(all_diseases)} diseases — Improved: {improved_dis}, Tied: {tied_dis}, Regressed: {regressed_dis}.*",
        "",
        "## 4. Key Takeaways & Recommendation",
        "",
        f"1. **Direct DPO Impact vs. SFT:** Net clinical gain of **{_net_str(trans_dpo_vs_sft)}** cases ({trans_dpo_vs_sft['wins']} wins / {_reg_str(trans_dpo_vs_sft)} regressions) directly relative to SFT, shifting Sensitivity {_d_pct(dpo_sens, sft_sens)} and Specificity {_d_pct(dpo_spec, sft_spec)}.",
        f"2. **Overall Lift vs. 8B Base:** SFT + DPO achieved **{_net_str(trans_dpo_vs_base)}** net gain vs. 8B Base (compared to **{_net_str(trans_sft_vs_base)}** for SFT alone).",
        f"3. **Semantic Grounding & Format:** Presentation Grounding changed by **{_d_flt(dpo_gnd, sft_gnd)}** ({_fmt_float(sft_gnd)} → {_fmt_float(dpo_gnd)}), BERTScore F1 changed by **{_d_flt(sem_d.get('bertscore_f1'), sem_s.get('bertscore_f1'))}**, and 3-Part Structure Compliance is **{_fmt_pct(dpo_fmt)}**.",
        f"4. **Recommendation:** {next_step}",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare 8B Base -> SFT -> SFT + DPO.")
    parser.add_argument("--dpo_log", default=None, help="Path to DPO Slurm stdout log (defaults to latest qlora-dpo-clinical-*.out)")
    parser.add_argument("--eval_summary_sft_comp", default="/home/koikk/HealthCareAgent/eval_results/comparison_summary.json")
    parser.add_argument("--eval_cases_sft_comp", default="/home/koikk/HealthCareAgent/eval_results/comparison_cases.jsonl")
    parser.add_argument("--eval_summary_dpo", default="/home/koikk/HealthCareAgent/eval_results/dpo_8b_sft/eval_summary_finetuned.json")
    parser.add_argument("--eval_records_dpo", default="/home/koikk/HealthCareAgent/eval_results/dpo_8b_sft/eval_records_finetuned.jsonl")
    parser.add_argument("--sft_adapter", default="/home/koikk/HealthCareAgent/checkpoints/final_adapter")
    parser.add_argument("--dpo_adapter", default="/home/koikk/HealthCareAgent/checkpoints/dpo_8b_sft/final_dpo_adapter")
    parser.add_argument("--report_path", default="/home/koikk/HealthCareAgent/output/model_comparison_sft_vs_dpo.md")
    args = parser.parse_args()

    dpo_log_path = args.dpo_log or _find_latest_dpo_log()
    dpo_log = parse_dpo_log(dpo_log_path)

    sft_comp_summary = _load_json(args.eval_summary_sft_comp)
    base_cases = _load_jsonl(args.eval_cases_sft_comp)
    eval_dpo = _load_json(args.eval_summary_dpo)
    records_dpo = _load_jsonl(args.eval_records_dpo)

    m_base = sft_comp_summary["base_metrics"]
    m_sft = sft_comp_summary["finetuned_metrics"]
    sft_meta = sft_comp_summary.get("metadata") or {}

    base_map = {c["pair_id"]: c for c in base_cases if "pair_id" in c}
    trans_sft_vs_base = compute_sft_vs_base_transitions(sft_comp_summary, base_cases)
    trans_dpo_vs_base = _count_transitions(
        base_map,
        records_dpo,
        lambda row: row.get("base_label_correct"),
    )
    trans_dpo_vs_sft = _count_transitions(
        base_map,
        records_dpo,
        lambda row: (
            row.get("clinical_transition") in ("CLINICAL_IMPROVED", "CLINICAL_RETAINED")
            if row.get("clinical_transition")
            else row.get("ft_label_correct")
        ),
    )

    sft_size_mb = get_dir_size_mb(args.sft_adapter)
    dpo_size_mb = get_dir_size_mb(args.dpo_adapter)

    report_md = render_report(
        dpo_log=dpo_log,
        sft_adapter=args.sft_adapter,
        dpo_adapter=args.dpo_adapter,
        sft_size_mb=sft_size_mb,
        dpo_size_mb=dpo_size_mb,
        m_base=m_base,
        m_sft=m_sft,
        m_dpo=eval_dpo,
        trans_sft_vs_base=trans_sft_vs_base,
        trans_dpo_vs_base=trans_dpo_vs_base,
        trans_dpo_vs_sft=trans_dpo_vs_sft,
        sft_meta=sft_meta,
    )

    out_dir = os.path.dirname(os.path.abspath(args.report_path))
    os.makedirs(out_dir, exist_ok=True)
    with open(args.report_path, "w", encoding="utf-8") as f:
        f.write(report_md)

    print(f"[SUCCESS] SFT vs. DPO comparison report saved to: {args.report_path}")


if __name__ == "__main__":
    main()
