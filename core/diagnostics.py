"""Shared token/length percentile diagnostics for SFT, RAFT, and DPO datasets."""

import math
from typing import Any, Dict, List, Optional, Sequence, Union


def compute_percentiles(values: Sequence[Union[int, float]]) -> Dict[str, float]:
    """Computes summary statistics and percentiles (min, p50, p90, p95, p99, max, mean)."""
    if not values:
        return {
            "count": 0,
            "min": 0.0,
            "p50": 0.0,
            "p90": 0.0,
            "p95": 0.0,
            "p99": 0.0,
            "max": 0.0,
            "mean": 0.0,
        }
    s = sorted(float(v) for v in values)
    n = len(s)

    def _pct(p: float) -> float:
        idx = min(n - 1, max(0, int(math.ceil(p * n)) - 1))
        return round(s[idx], 2)

    return {
        "count": n,
        "min": round(s[0], 2),
        "p50": _pct(0.50),
        "p90": _pct(0.90),
        "p95": _pct(0.95),
        "p99": _pct(0.99),
        "max": round(s[-1], 2),
        "mean": round(sum(s) / n, 2),
    }


def _estimate_tokens(text: str, tokenizer: Any = None) -> int:
    if not text:
        return 0
    if tokenizer is not None:
        try:
            return len(tokenizer.encode(text, add_special_tokens=False))
        except Exception:
            pass
    return max(1, int(round(len(text) / 4.0)))


def compute_length_diagnostics(
    records: Sequence[Dict[str, Any]],
    thresholds: Sequence[int] = (4096, 6144),
    tokenizer: Any = None,
) -> Dict[str, Any]:
    """
    Computes prompt, completion, and total token length percentiles across
    ChatML `messages` rows or DPO (`prompt`/`chosen`/`rejected`) rows,
    plus counts exceeding each configured token threshold.
    """
    prompt_lens: List[int] = []
    completion_lens: List[int] = []
    total_lens: List[int] = []

    for rec in records:
        if not isinstance(rec, dict):
            continue
        msgs = rec.get("messages")
        if isinstance(msgs, list) and len(msgs) >= 2:
            prompt_text = "\n".join(
                str(m.get("content", "")) for m in msgs[:-1] if isinstance(m, dict)
            )
            comp_text = str(msgs[-1].get("content", "")) if isinstance(msgs[-1], dict) else ""
        else:
            prompt_text = str(rec.get("prompt") or rec.get("input") or "")
            if rec.get("retrieved_context"):
                prompt_text = f"{prompt_text}\n{rec['retrieved_context']}"
            chosen = rec.get("chosen") or rec.get("target_output") or ""
            rejected = rec.get("rejected") or ""
            comp_text = chosen if len(str(chosen)) >= len(str(rejected)) else rejected

        p_tok = _estimate_tokens(prompt_text, tokenizer=tokenizer)
        c_tok = _estimate_tokens(str(comp_text), tokenizer=tokenizer)
        prompt_lens.append(p_tok)
        completion_lens.append(c_tok)
        total_lens.append(p_tok + c_tok)

    exceed_counts: Dict[str, int] = {}
    for thresh in thresholds:
        exceed_counts[f"gt_{int(thresh)}"] = sum(1 for t in total_lens if t > thresh)

    return {
        "mode": "tokenizer" if tokenizer is not None else "approx_chars_div_4",
        "num_records": len(total_lens),
        "prompt_tokens": compute_percentiles(prompt_lens),
        "completion_tokens": compute_percentiles(completion_lens),
        "total_tokens": compute_percentiles(total_lens),
        "exceed_thresholds": exceed_counts,
    }
