"""Build the SFT-side RAFT training dataset from `train_sft.jsonl` and black-box LightRAG contexts.

Follows `docs/raft_lightrag_guideline.md` Phase 2 strictly:
- Uses 100% of `dataset/train_sft.jsonl` (1,756 records, no held-out val split).
- Never touches `dataset/test_benchmark.jsonl` except for zero-leakage assertions.
- Extracts KB IDs via `case_id` or `document_id` and normalizes disease names via
  `core.diseases.normalize_disease_name`.
- Assigns stratified `(disease x clinical_label)` records into 60 / 25 / 15 RAFT buckets
  using content-based hit/miss matching (`check_disease_match`) rather than `ir_metrics["recall@5"]`:
    * Bucket A (60%): Hit / Oracle + Distractor (neutral LightRAG-native injection, random placement)
    * Bucket B (25%): Distractor-Only (clean hard negatives with zero target-disease text leaks)
    * Bucket C (15%): No-RAG (empty context)
"""

import argparse
import json
import math
import os
import random
import re
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import (
    DEFAULT_KB_FILE,
    DEFAULT_TEST_FILE,
    DEFAULT_TRAIN_FILE,
    load_hf_token,
)
from core.dataset import load_cases_from_source
from core.diseases import DISEASE_ALIASES, check_disease_match, normalize_disease_name
from core.modeling import build_4bit_bnb_config
from core.prompts import DEFAULT_SYSTEM_PROMPT, format_positive_diseases_prompt

DEFAULT_CONTEXTS_PATH = "dataset/raft_dataset/train_sft_lightrag_contexts.jsonl"
DEFAULT_OUTPUT_PATH = "dataset/raft_dataset/train_raft.jsonl"
DEFAULT_STATS_PATH = "dataset/raft_dataset/raft_dataset_summary.json"
DEFAULT_LIGHTRAG_WORKING_DIR = "lightrag_rag_kb_wd"
DEFAULT_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

BUCKET_A = "A_hit_oracle_distractor"
BUCKET_B = "B_distractor_only"
BUCKET_C = "C_no_rag"

DEFAULT_CONFUSION_TOP_K = 5

_LIGHTRAG_REL_BLOCK_RE = re.compile(
    r"(Knowledge Graph Data \(Relationship\):\s*```json\s*)(.*?)(\s*```)",
    re.DOTALL,
)


def _context_mentions_disease(ctx_str: str, norm_disease: str) -> bool:
    """Returns True iff `ctx_str` mentions `norm_disease` (or one of its clinical aliases)."""
    return bool(ctx_str and norm_disease and check_disease_match(ctx_str, norm_disease))


def build_empirical_confusion_map(
    train_cases: Sequence[Dict[str, Any]],
    context_cache: Optional[Dict[str, Dict[str, Any]]] = None,
    top_k: int = DEFAULT_CONFUSION_TOP_K,
    use_retrieval_contexts: bool = True,
    same_case_weight: float = 3.0,
    neg_diff_weight: float = 2.0,
    pos_diff_weight: float = 1.0,
    reverse_diff_factor: float = 0.5,
    rag_miss_weight: float = 3.0,
    rag_hit_weight: float = 1.0,
) -> Tuple[Dict[str, Dict[str, float]], Dict[str, Any]]:
    """
    Builds a leak-free weighted disease confusion map strictly from training data:
      1. Same-patient (`case_id`) multi-disease co-evaluations in `train_cases` (symmetric).
      2. Differential mentions in `assessment_and_confirmation` of `train_cases` (semi-symmetric).
      3. Wrong-disease mentions in cached LightRAG training contexts (`context_cache`, directed),
         guarded so only `pair_id`s belonging to `train_cases` are read.
    """
    canonical_diseases = sorted(DISEASE_ALIASES.keys())
    scores: Dict[str, Counter] = defaultdict(Counter)

    same_case_pair_events = 0
    diff_mention_events = 0
    rag_miss_events = 0
    rag_hit_events = 0

    # Signal 1: Same-patient (case_id) co-evaluations (symmetric)
    by_case: Dict[str, set] = defaultdict(set)
    for item in train_cases:
        cid = _extract_case_id(item)
        norm_d = normalize_disease_name(str(item.get("target_disease") or ""))
        if cid and norm_d:
            by_case[cid].add(norm_d)

    for ds in by_case.values():
        if len(ds) > 1:
            ds_list = sorted(ds)
            for i in range(len(ds_list)):
                for j in range(i + 1, len(ds_list)):
                    d1, d2 = ds_list[i], ds_list[j]
                    scores[d1][d2] += same_case_weight
                    scores[d2][d1] += same_case_weight
                    same_case_pair_events += 1

    # Signal 2: Differential mentions in assessment_and_confirmation (semi-symmetric)
    for item in train_cases:
        src = normalize_disease_name(str(item.get("target_disease") or ""))
        if not src:
            continue
        lbl = str(item.get("clinical_label") or "").strip().upper()
        ans = str(item.get("assessment_and_confirmation") or "")
        if not ans:
            continue
        w = neg_diff_weight if lbl == "NEGATIVE" else pos_diff_weight
        for tgt in canonical_diseases:
            if tgt != src and check_disease_match(ans, tgt):
                scores[src][tgt] += w
                if reverse_diff_factor > 0:
                    scores[tgt][src] += w * reverse_diff_factor
                diff_mention_events += 1

    # Signal 3: LightRAG retrieval co-occurrence / misses on training cases (directed)
    if use_retrieval_contexts and context_cache:
        train_pair_ids = {
            str(it.get("pair_id") or "") for it in train_cases if str(it.get("pair_id") or "")
        }
        for pid, rec in context_cache.items():
            if train_pair_ids and str(pid) not in train_pair_ids:
                continue
            ctx_str = str(rec.get("retrieved_context") or "").strip()
            if not ctx_str:
                continue
            src = normalize_disease_name(str(rec.get("target_disease") or ""))
            if not src:
                continue
            is_miss = not _context_mentions_disease(ctx_str, src)
            w = rag_miss_weight if is_miss else rag_hit_weight
            for tgt in canonical_diseases:
                if tgt != src and check_disease_match(ctx_str, tgt):
                    scores[src][tgt] += w
                    if is_miss:
                        rag_miss_events += 1
                    else:
                        rag_hit_events += 1

    confusion_map: Dict[str, Dict[str, float]] = {}
    for src in sorted(scores.keys()):
        pruned = {
            tgt: round(float(val), 2)
            for tgt, val in scores[src].most_common(top_k)
            if val > 0
        }
        if pruned:
            confusion_map[src] = pruned

    meta: Dict[str, Any] = {
        "method": "empirical_train_only",
        "top_k": top_k,
        "used_retrieval_contexts": bool(use_retrieval_contexts and (rag_miss_events + rag_hit_events) > 0),
        "covered_diseases": len(confusion_map),
        "signals": {
            "same_case_pair_events": same_case_pair_events,
            "diff_mention_events": diff_mention_events,
            "rag_miss_events": rag_miss_events,
            "rag_hit_events": rag_hit_events,
        },
        "confusion_map": confusion_map,
    }
    return confusion_map, meta


def _read_jsonl(path: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            records.append(json.loads(line))
    return records


def _extract_case_id(rec: Dict[str, Any]) -> str:
    return str(rec.get("case_id") or rec.get("document_id") or "").strip()


def load_context_cache(cache_path: Optional[str]) -> Dict[str, Dict[str, Any]]:
    cached: Dict[str, Dict[str, Any]] = {}
    if not cache_path or not os.path.isfile(cache_path):
        return cached
    with open(cache_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            pid = str(rec.get("pair_id") or "").strip()
            if pid:
                cached[pid] = rec
    return cached


def verify_zero_leakage(
    train_records: Sequence[Dict[str, Any]],
    test_records: Sequence[Dict[str, Any]],
    kb_records: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Asserts zero patient `case_id`/`document_id` overlap between train and test/KB."""
    train_case_ids = {_extract_case_id(r) for r in train_records if _extract_case_id(r)}
    test_case_ids = {_extract_case_id(r) for r in test_records if _extract_case_id(r)}
    kb_case_ids = {_extract_case_id(r) for r in kb_records if _extract_case_id(r)}

    train_test_overlap = sorted(train_case_ids & test_case_ids)
    train_kb_overlap = sorted(train_case_ids & kb_case_ids)

    if len(train_test_overlap) != 0:
        raise AssertionError(
            f"Leakage detected: {len(train_test_overlap)} overlapping case_id(s) "
            f"between train and test (sample: {train_test_overlap[:5]})"
        )
    if len(train_kb_overlap) != 0:
        raise AssertionError(
            f"Leakage detected: {len(train_kb_overlap)} overlapping case_id/document_id(s) "
            f"between train and KB (sample: {train_kb_overlap[:5]})"
        )

    return {
        "train_unique_case_ids": len(train_case_ids),
        "test_unique_case_ids": len(test_case_ids),
        "kb_unique_case_ids": len(kb_case_ids),
        "train_test_overlap": len(train_test_overlap),
        "train_kb_overlap": len(train_kb_overlap),
    }


def _build_oracle_body(kb_rec: Dict[str, Any], max_chars: int = 1200) -> str:
    retrieval_ctx = str(kb_rec.get("retrieval_context") or "").strip()
    gold_diag = str(kb_rec.get("gold_diagnosis") or "").strip()

    body_parts: List[str] = []
    if retrieval_ctx:
        body_parts.append(retrieval_ctx)
    if gold_diag:
        body_parts.append(gold_diag)
    body = "\n".join(body_parts).strip()

    budget = max(120, max_chars)
    if len(body) > budget:
        if gold_diag and retrieval_ctx:
            # Preserve `gold_diagnosis` (definitive diagnosis & confirmatory evidence)
            # within budget, reserving at least 200 chars for presentation when possible.
            if len(gold_diag) <= budget - 200:
                ctx_budget = max(60, budget - len(gold_diag) - 6)
                clipped_ctx = retrieval_ctx[:ctx_budget].rstrip() + "..."
                body = f"{clipped_ctx}\n{gold_diag}"
            else:
                ctx_budget = min(len(retrieval_ctx), max(60, budget // 3))
                diag_budget = max(60, budget - ctx_budget - 6)
                clipped_ctx = retrieval_ctx[:ctx_budget].rstrip() + "..."
                clipped_diag = gold_diag[:diag_budget].rstrip() + "..."
                body = f"{clipped_ctx}\n{clipped_diag}"
        else:
            body = body[: budget - 3].rstrip() + "..."
    return body


def inject_oracle_into_context(
    raw_ctx: str,
    kb_rec: Dict[str, Any],
    rng: random.Random,
    max_chars: int = 1200,
) -> str:
    """
    Injects a KB reference case neutrally without train-only `[Oracle ...]` tags
    and at a randomized position.

    - If `raw_ctx` contains a LightRAG `Knowledge Graph Data (Relationship):` JSON block,
      inserts a LightRAG-native JSON line into that block at a random line index.
    - Otherwise, formats a neutral `[Reference Case]` block and randomly places it
      before or after `raw_ctx` (or returns it alone when `raw_ctx` is empty).
    """
    target_disease = str(kb_rec.get("target_disease") or "Infectious Disease").strip()
    body = _build_oracle_body(kb_rec, max_chars=max_chars)
    cleaned_ctx = str(raw_ctx or "").strip()

    if cleaned_ctx:
        match = _LIGHTRAG_REL_BLOCK_RE.search(cleaned_ctx)
        if match:
            oracle_entry = json.dumps(
                {
                    "entity1": target_disease,
                    "entity2": "Patient",
                    "description": body,
                },
                ensure_ascii=False,
            )
            rel_lines = [ln for ln in match.group(2).splitlines() if ln.strip()]
            insert_idx = rng.randint(0, len(rel_lines))
            rel_lines.insert(insert_idx, oracle_entry)
            new_block = f"{match.group(1)}" + "\n".join(rel_lines) + f"{match.group(3)}"
            return cleaned_ctx[: match.start()] + new_block + cleaned_ctx[match.end() :]

    snippet = f"[Reference Case]\n{body}".strip()
    if not cleaned_ctx:
        return snippet
    if rng.choice([True, False]):
        return f"{snippet}\n\n{cleaned_ctx}"
    return f"{cleaned_ctx}\n\n{snippet}"


def build_kb_oracle_index(
    kb_records: Sequence[Dict[str, Any]],
) -> Dict[str, List[Dict[str, Any]]]:
    """Indexes KB rows by normalized disease, preferring POSITIVE records."""
    pos_by_disease: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    all_by_disease: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for rec in kb_records:
        norm_d = normalize_disease_name(str(rec.get("target_disease") or ""))
        if not norm_d:
            continue
        all_by_disease[norm_d].append(rec)
        if str(rec.get("clinical_label") or "").strip().upper() == "POSITIVE":
            pos_by_disease[norm_d].append(rec)

    index: Dict[str, List[Dict[str, Any]]] = {}
    for norm_d, recs in all_by_disease.items():
        index[norm_d] = pos_by_disease[norm_d] if pos_by_disease[norm_d] else recs
    return index


def _allocate_bucket_counts(
    n: int,
    ratios: Tuple[float, float, float],
) -> Tuple[int, int, int]:
    """Allocates `n` items across 3 buckets using largest-remainder rounding."""
    if n <= 0:
        return (0, 0, 0)
    total_r = sum(ratios)
    norm_r = [r / total_r for r in ratios]
    raw = [n * r for r in norm_r]
    counts = [int(math.floor(x)) for x in raw]
    remainder = n - sum(counts)
    order = sorted(range(3), key=lambda i: (raw[i] - counts[i], norm_r[i], -i), reverse=True)
    for i in order[:remainder]:
        counts[i] += 1
    return (counts[0], counts[1], counts[2])


def allocate_stratum_buckets(
    stratum_sizes: Dict[Tuple[str, str], int],
    ratios: Tuple[float, float, float],
    rng: random.Random,
) -> Dict[Tuple[str, str], Tuple[int, int, int]]:
    """
    Allocates `(n_a, n_b, n_c)` per `(disease, label)` stratum so global totals
    match `ratios` closely while preserving every record and small-class balance.
    """
    total = sum(stratum_sizes.values())
    if total == 0:
        return {}

    target_global = _allocate_bucket_counts(total, ratios)
    total_r = sum(ratios)
    norm_r = [r / total_r for r in ratios]

    allocs: Dict[Tuple[str, str], List[int]] = {}
    frac_info: List[Tuple[Tuple[str, str], List[float]]] = []
    for key in sorted(stratum_sizes.keys()):
        n = stratum_sizes[key]
        raw = [n * r for r in norm_r]
        base = [int(math.floor(x)) for x in raw]
        allocs[key] = base
        frac_info.append((key, [raw[i] - base[i] for i in range(3)]))

    # First assign per-stratum remainders to match exact stratum sizes and global targets.
    # Start from largest-remainder per stratum, then rebalance exact global counts if off by rounding.
    for key, fracs in frac_info:
        rem = stratum_sizes[key] - sum(allocs[key])
        if rem > 0:
            order = sorted(range(3), key=lambda i: (fracs[i], rng.random()), reverse=True)
            for i in order[:rem]:
                allocs[key][i] += 1

    # Rebalance across strata so global bucket totals match `target_global` exactly.
    current_global = [sum(allocs[k][i] for k in allocs) for i in range(3)]
    for over_idx in range(3):
        while current_global[over_idx] > target_global[over_idx]:
            under_candidates = [u for u in range(3) if current_global[u] < target_global[u]]
            if not under_candidates:
                break
            under_idx = under_candidates[0]
            # Move 1 slot from the stratum with the smallest fractional claim to `over_idx`
            # and largest fractional claim to `under_idx`.
            frac_map = dict(frac_info)
            eligible = [k for k in allocs if allocs[k][over_idx] > 0]
            if not eligible:
                break
            best_k = max(
                eligible,
                key=lambda k: (frac_map[k][under_idx] - frac_map[k][over_idx], allocs[k][over_idx]),
            )
            allocs[best_k][over_idx] -= 1
            allocs[best_k][under_idx] += 1
            current_global[over_idx] -= 1
            current_global[under_idx] += 1

    return {k: (v[0], v[1], v[2]) for k, v in allocs.items()}


def pick_distractor_context(
    target_norm_disease: str,
    contexts_by_disease: Dict[str, List[Dict[str, Any]]],
    rng: random.Random,
    confusion_map: Optional[Mapping[str, Any]] = None,
) -> Tuple[str, str]:
    """
    Selects a cached LightRAG context from a *different* disease whose text does NOT
    mention `target_norm_disease` (or its aliases), prioritizing high-confusion pairs
    (weighted sampling when a score mapping is provided).
    Returns `(context_str, source_norm_disease)`.
    """
    clean_by_disease: Dict[str, List[Dict[str, Any]]] = {}
    for d, recs in contexts_by_disease.items():
        if d == target_norm_disease or not recs:
            continue
        clean_recs = [
            rec for rec in recs
            if str(rec.get("retrieved_context") or "").strip()
            and not _context_mentions_disease(
                str(rec.get("retrieved_context") or ""), target_norm_disease
            )
        ]
        if clean_recs:
            clean_by_disease[d] = clean_recs

    entry = (confusion_map or {}).get(target_norm_disease)
    src_disease: Optional[str] = None

    if isinstance(entry, Mapping):
        weighted = [
            (d, float(w))
            for d, w in entry.items()
            if d != target_norm_disease and float(w) > 0 and clean_by_disease.get(d)
        ]
        if weighted:
            candidates, weights = zip(*weighted)
            src_disease = rng.choices(candidates, weights=weights, k=1)[0]
    elif entry and not isinstance(entry, str):
        preferred = [
            d for d in entry
            if d != target_norm_disease and clean_by_disease.get(d)
        ]
        if preferred:
            src_disease = rng.choice(preferred)

    if src_disease is None:
        others = [d for d, recs in clean_by_disease.items() if recs]
        if not others:
            raise ValueError(
                f"No clean wrong-disease LightRAG contexts available (without mentioning "
                f"'{target_norm_disease}') to swap for '{target_norm_disease}'."
            )
        src_disease = rng.choice(others)

    chosen = rng.choice(clean_by_disease[src_disease])
    return str(chosen.get("retrieved_context") or "").strip(), src_disease


def _percentiles(values: Sequence[float]) -> Dict[str, float]:
    if not values:
        return {"min": 0, "p50": 0, "p95": 0, "p99": 0, "max": 0, "mean": 0.0}
    s = sorted(values)
    n = len(s)

    def _pct(p: float) -> float:
        idx = (n - 1) * p
        lo = int(math.floor(idx))
        hi = int(math.ceil(idx))
        if lo == hi:
            return float(s[lo])
        return float(s[lo] + (s[hi] - s[lo]) * (idx - lo))

    return {
        "min": round(float(s[0]), 1),
        "p50": round(_pct(0.50), 1),
        "p95": round(_pct(0.95), 1),
        "p99": round(_pct(0.99), 1),
        "max": round(float(s[-1]), 1),
        "mean": round(float(sum(s)) / n, 1),
    }


def compute_length_diagnostics(
    rows: Sequence[Dict[str, Any]],
    tokenizer_model: Optional[str] = None,
) -> Dict[str, Any]:
    char_lens: List[int] = []
    est_tok_lens: List[float] = []
    rendered_texts: List[str] = []

    for r in rows:
        msgs = r["messages"]
        total_chars = sum(len(m["content"]) for m in msgs)
        char_lens.append(total_chars)
        est_tok_lens.append(total_chars / 4.0)
        rendered_texts.append(msgs)

    diag: Dict[str, Any] = {
        "char_lengths": _percentiles(char_lens),
        "estimated_token_lengths_chars_div_4": _percentiles(est_tok_lens),
        "est_over_3072": sum(1 for t in est_tok_lens if t > 3072),
        "est_over_4096": sum(1 for t in est_tok_lens if t > 4096),
    }

    if tokenizer_model:
        try:
            from transformers import AutoTokenizer

            tokenizer = AutoTokenizer.from_pretrained(tokenizer_model)
            exact_lens: List[int] = []
            for msgs in rendered_texts:
                txt = tokenizer.apply_chat_template(msgs, tokenize=False)
                exact_lens.append(len(tokenizer.encode(txt, add_special_tokens=False)))
            diag["exact_token_lengths"] = _percentiles(exact_lens)
            diag["exact_tokenizer_model"] = tokenizer_model
            diag["exact_over_3072"] = sum(1 for t in exact_lens if t > 3072)
            diag["exact_over_4096"] = sum(1 for t in exact_lens if t > 4096)
        except Exception as e:
            diag["exact_token_lengths_error"] = str(e)

    return diag


def collect_missing_lightrag_contexts(
    train_cases: List[Dict[str, Any]],
    contexts_path: str,
    base_model: str,
    working_dir: str,
    mode: str,
    top_k: int,
    chunk_top_k: int,
    max_entity_tokens: int,
    max_relation_tokens: int,
    max_total_tokens: int,
    embedding_model: str,
    device: str = "cuda",
) -> Dict[str, Dict[str, Any]]:
    """Collects missing LightRAG train contexts using the read-only black-box retriever."""
    existing = load_context_cache(contexts_path)
    missing = [c for c in train_cases if str(c.get("pair_id") or "") not in existing]
    if not missing:
        print(f"All {len(train_cases)} train pair_ids are already cached in '{contexts_path}'. Skipping LLM load.")
        return existing

    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from hybrid_eval.lightrag_retriever import retrieve_contexts_for_cases

    print(f"Collecting {len(missing)}/{len(train_cases)} missing LightRAG train contexts using {base_model}...")
    tokenizer = AutoTokenizer.from_pretrained(base_model)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    model_kwargs: Dict[str, Any] = {}
    if torch.cuda.is_available():
        model_kwargs["quantization_config"] = build_4bit_bnb_config()
        model_kwargs["device_map"] = "auto"
        resolved_device = "cuda"
    else:
        resolved_device = device if device != "cuda" else "cpu"

    model = AutoModelForCausalLM.from_pretrained(base_model, **model_kwargs)
    model.eval()

    os.makedirs(os.path.dirname(os.path.abspath(contexts_path)), exist_ok=True)
    retrieve_contexts_for_cases(
        test_cases=train_cases,
        model=model,
        tokenizer=tokenizer,
        working_dir=working_dir,
        mode=mode,
        top_k=top_k,
        chunk_top_k=chunk_top_k,
        max_entity_tokens=max_entity_tokens,
        max_relation_tokens=max_relation_tokens,
        max_total_tokens=max_total_tokens,
        embedding_model=embedding_model,
        cache_path=contexts_path,
        device=resolved_device,
    )
    del model
    return load_context_cache(contexts_path)


def build_raft_records(
    train_cases: Sequence[Dict[str, Any]],
    kb_records: Sequence[Dict[str, Any]],
    context_cache: Dict[str, Dict[str, Any]],
    bucket_ratios: Tuple[float, float, float] = (0.60, 0.25, 0.15),
    oracle_max_chars: int = 1200,
    seed: int = 42,
    include_candidate_hint: bool = False,
    confusion_map: Optional[Mapping[str, Any]] = None,
    confusion_top_k: int = DEFAULT_CONFUSION_TOP_K,
    use_retrieval_contexts_for_confusion: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Assigns all training cases into stratified 60/25/15 RAFT buckets and builds ChatML rows."""
    rng = random.Random(seed)
    kb_index = build_kb_oracle_index(kb_records)

    if confusion_map is None:
        resolved_confusion_map, confusion_meta = build_empirical_confusion_map(
            train_cases=train_cases,
            context_cache=context_cache,
            top_k=confusion_top_k,
            use_retrieval_contexts=use_retrieval_contexts_for_confusion,
        )
    else:
        resolved_confusion_map = confusion_map
        confusion_meta = {
            "method": "custom_override",
            "covered_diseases": len(confusion_map),
        }

    # Index non-empty cached LightRAG contexts by normalized disease for Bucket B swapping.
    contexts_by_disease: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for rec in context_cache.values():
        ctx_str = str(rec.get("retrieved_context") or "").strip()
        if not ctx_str:
            continue
        norm_d = normalize_disease_name(str(rec.get("target_disease") or ""))
        if norm_d:
            contexts_by_disease[norm_d].append(rec)

    # Group train cases by (normalized_disease, clinical_label).
    strata: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for item in train_cases:
        norm_d = normalize_disease_name(str(item.get("target_disease") or ""))
        label = str(item.get("clinical_label") or "POSITIVE").strip().upper()
        strata[(norm_d, label)].append(item)

    stratum_sizes = {k: len(v) for k, v in strata.items()}
    stratum_allocs = allocate_stratum_buckets(stratum_sizes, bucket_ratios, rng)

    output_rows: List[Dict[str, Any]] = []
    bucket_counts: Counter = Counter()
    source_counts: Counter = Counter()
    per_disease_buckets: Dict[str, Counter] = defaultdict(Counter)
    missing_ctx_count = 0
    content_hit_count = 0
    content_miss_count = 0
    ir_recall5_false_hits = 0
    ir_recall5_false_misses = 0
    bucket_b_target_disease_text_leaks = 0

    for key in sorted(strata.keys()):
        norm_d, label = key
        items = list(strata[key])
        n_a, n_b, n_c = stratum_allocs[key]

        hits: List[Dict[str, Any]] = []
        misses: List[Dict[str, Any]] = []
        for it in items:
            pid = str(it.get("pair_id") or "")
            ctx_rec = context_cache.get(pid)
            if ctx_rec is None:
                missing_ctx_count += 1
                content_miss_count += 1
                misses.append(it)
                continue
            raw_ctx = str(ctx_rec.get("retrieved_context") or "").strip()
            r5 = float((ctx_rec.get("ir_metrics") or {}).get("recall@5", 0.0))
            is_content_hit = bool(raw_ctx and _context_mentions_disease(raw_ctx, norm_d))
            if is_content_hit:
                content_hit_count += 1
                if r5 < 1.0:
                    ir_recall5_false_misses += 1
                hits.append(it)
            else:
                content_miss_count += 1
                if r5 >= 1.0:
                    ir_recall5_false_hits += 1
                misses.append(it)

        rng.shuffle(hits)
        rng.shuffle(misses)

        # Bucket A: prioritize real LightRAG hits; fill shortfall from misses + 1 KB oracle snippet.
        a_items: List[Tuple[Dict[str, Any], bool]] = []  # (item, is_hit)
        take_hits = min(n_a, len(hits))
        a_items.extend((it, True) for it in hits[:take_hits])
        rem_hits = hits[take_hits:]

        rem_a = n_a - len(a_items)
        take_miss_for_a = min(rem_a, len(misses))
        a_items.extend((it, False) for it in misses[:take_miss_for_a])
        rem_misses = misses[take_miss_for_a:]

        # Bucket B: prioritize remaining real LightRAG misses; fill shortfall by wrong-disease swap.
        b_items: List[Tuple[Dict[str, Any], bool]] = []  # (item, is_real_miss)
        take_miss_for_b = min(n_b, len(rem_misses))
        b_items.extend((it, True) for it in rem_misses[:take_miss_for_b])
        rem_misses = rem_misses[take_miss_for_b:]

        rem_b = n_b - len(b_items)
        take_hits_for_b = min(rem_b, len(rem_hits))
        b_items.extend((it, False) for it in rem_hits[:take_hits_for_b])
        rem_hits = rem_hits[take_hits_for_b:]

        # Bucket C: whatever remains (exact count n_c).
        c_items = rem_hits + rem_misses
        assert len(a_items) == n_a and len(b_items) == n_b and len(c_items) == n_c, (
            f"Bucket allocation mismatch for stratum {key}: "
            f"got ({len(a_items)}, {len(b_items)}, {len(c_items)}), expected ({n_a}, {n_b}, {n_c})"
        )

        # Materialize Bucket A rows
        for it, is_hit in a_items:
            pid = str(it.get("pair_id") or "")
            ctx_rec = context_cache.get(pid) or {}
            raw_ctx = str(ctx_rec.get("retrieved_context") or "").strip()
            ir_metrics = ctx_rec.get("ir_metrics") or {}
            if is_hit:
                final_ctx = raw_ctx
                source = "real_lightrag_hit"
                swap_src = None
            else:
                oracle_pool = kb_index.get(norm_d, [])
                if not oracle_pool:
                    raise ValueError(f"No KB oracle records found for normalized disease '{norm_d}'.")
                final_ctx = inject_oracle_into_context(
                    raw_ctx=raw_ctx,
                    kb_rec=rng.choice(oracle_pool),
                    rng=rng,
                    max_chars=oracle_max_chars,
                )
                source = "oracle_plus_lightrag_miss"
                swap_src = None

            output_rows.append(
                _build_output_row(
                    item=it,
                    bucket=BUCKET_A,
                    source=source,
                    retrieved_context=final_ctx,
                    ir_metrics=ir_metrics,
                    swap_source_disease=swap_src,
                    include_candidate_hint=include_candidate_hint,
                )
            )
            bucket_counts[BUCKET_A] += 1
            source_counts[source] += 1
            per_disease_buckets[norm_d][BUCKET_A] += 1

        # Materialize Bucket B rows
        for it, is_real_miss in b_items:
            pid = str(it.get("pair_id") or "")
            ctx_rec = context_cache.get(pid) or {}
            raw_ctx = str(ctx_rec.get("retrieved_context") or "").strip()
            ir_metrics = ctx_rec.get("ir_metrics") or {}
            if is_real_miss and raw_ctx and not _context_mentions_disease(raw_ctx, norm_d):
                final_ctx = raw_ctx
                source = "real_lightrag_miss"
                swap_src = None
            else:
                final_ctx, swap_src = pick_distractor_context(
                    target_norm_disease=norm_d,
                    contexts_by_disease=contexts_by_disease,
                    rng=rng,
                    confusion_map=resolved_confusion_map,
                )
                source = "swapped_confusion_distractor"

            if _context_mentions_disease(final_ctx, norm_d):
                bucket_b_target_disease_text_leaks += 1
                raise AssertionError(
                    f"Bucket B distractor leaked target disease '{norm_d}' for pair_id={pid}"
                )

            output_rows.append(
                _build_output_row(
                    item=it,
                    bucket=BUCKET_B,
                    source=source,
                    retrieved_context=final_ctx,
                    ir_metrics=ir_metrics,
                    swap_source_disease=swap_src,
                    include_candidate_hint=include_candidate_hint,
                )
            )
            bucket_counts[BUCKET_B] += 1
            source_counts[source] += 1
            per_disease_buckets[norm_d][BUCKET_B] += 1

        # Materialize Bucket C rows
        for it in c_items:
            pid = str(it.get("pair_id") or "")
            ctx_rec = context_cache.get(pid) or {}
            ir_metrics = ctx_rec.get("ir_metrics") or {}
            output_rows.append(
                _build_output_row(
                    item=it,
                    bucket=BUCKET_C,
                    source="empty_no_rag",
                    retrieved_context="",
                    ir_metrics=ir_metrics,
                    swap_source_disease=None,
                    include_candidate_hint=include_candidate_hint,
                )
            )
            bucket_counts[BUCKET_C] += 1
            source_counts["empty_no_rag"] += 1
            per_disease_buckets[norm_d][BUCKET_C] += 1

    rng.shuffle(output_rows)

    n_total = len(output_rows)
    stats = {
        "total_records": n_total,
        "missing_from_context_cache": missing_ctx_count,
        "content_hit_count": content_hit_count,
        "content_miss_count": content_miss_count,
        "ir_recall5_false_hits": ir_recall5_false_hits,
        "ir_recall5_false_misses": ir_recall5_false_misses,
        "bucket_b_target_disease_text_leaks": bucket_b_target_disease_text_leaks,
        "bucket_ratios_requested": {
            BUCKET_A: bucket_ratios[0],
            BUCKET_B: bucket_ratios[1],
            BUCKET_C: bucket_ratios[2],
        },
        "bucket_counts": dict(bucket_counts),
        "bucket_shares": {
            k: round(bucket_counts[k] / n_total, 4) if n_total else 0.0
            for k in (BUCKET_A, BUCKET_B, BUCKET_C)
        },
        "context_source_counts": dict(source_counts),
        "label_counts": dict(Counter(r["clinical_label"] for r in output_rows)),
        "per_disease_buckets": {
            d: dict(per_disease_buckets[d]) for d in sorted(per_disease_buckets.keys())
        },
        "confusion_map_diagnostics": confusion_meta,
    }
    return output_rows, stats


def _build_output_row(
    item: Dict[str, Any],
    bucket: str,
    source: str,
    retrieved_context: str,
    ir_metrics: Dict[str, Any],
    swap_source_disease: Optional[str],
    include_candidate_hint: bool,
) -> Dict[str, Any]:
    target_disease = item["target_disease"]
    clinical_label = item["clinical_label"]
    clinical_presentation = item["clinical_presentation"]
    target_output = item["target_output"]

    user_prompt = format_positive_diseases_prompt(
        clinical_findings=clinical_presentation,
        target_disease=target_disease,
        include_candidate_hint=include_candidate_hint,
        retrieved_context=retrieved_context if retrieved_context else None,
    )

    return {
        "pair_id": item["pair_id"],
        "case_id": item["case_id"],
        "target_disease": target_disease,
        "clinical_label": clinical_label,
        "dataset_label": clinical_label,
        "quality_ranking_score": item.get("quality_ranking_score"),
        "split": item.get("split") or "train",
        "raft_bucket": bucket,
        "raft_context_source": source,
        "distractor_source_disease": swap_source_disease,
        "retrieved_context": retrieved_context,
        "retrieved_context_chars": len(retrieved_context),
        "ir_metrics": ir_metrics,
        "clinical_presentation": clinical_presentation,
        "assessment_and_confirmation": item["assessment_and_confirmation"],
        "target_output": target_output,
        "messages": [
            {"role": "system", "content": DEFAULT_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
            {"role": "assistant", "content": target_output},
        ],
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build SFT-side RAFT training dataset (60/25/15) from train_sft.jsonl and LightRAG contexts."
    )
    parser.add_argument("--train_path", type=str, default=DEFAULT_TRAIN_FILE)
    parser.add_argument("--kb_path", type=str, default=DEFAULT_KB_FILE)
    parser.add_argument("--test_path", type=str, default=DEFAULT_TEST_FILE)
    parser.add_argument("--contexts_path", type=str, default=DEFAULT_CONTEXTS_PATH)
    parser.add_argument("--output_path", type=str, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument("--stats_path", type=str, default=DEFAULT_STATS_PATH)
    parser.add_argument("--bucket_a_ratio", type=float, default=0.60)
    parser.add_argument("--bucket_b_ratio", type=float, default=0.25)
    parser.add_argument("--bucket_c_ratio", type=float, default=0.15)
    parser.add_argument("--oracle_max_chars", type=int, default=1200)
    parser.add_argument("--confusion_top_k", type=int, default=DEFAULT_CONFUSION_TOP_K, help="Max empirical confusable diseases retained per target disease")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--include_candidate_hint", action="store_true", help="Include Candidate Target Disease hint (default: False)")
    parser.add_argument("--no_candidate_hint", action="store_true", help="Omit Candidate Target Disease hint (default behavior)")

    # Black-box LightRAG collection flags (optional; skipped when all pair_ids are cached)
    parser.add_argument("--collect_contexts", action="store_true", help="Run read-only LightRAG retriever for uncached train pair_ids")
    parser.add_argument("--base_model", type=str, default="meta-llama/Llama-3.1-8B-Instruct")
    parser.add_argument("--lightrag_working_dir", type=str, default=DEFAULT_LIGHTRAG_WORKING_DIR)
    parser.add_argument("--lightrag_mode", type=str, default="mix", choices=["mix", "hybrid", "local", "global", "naive"])
    parser.add_argument("--lightrag_top_k", type=int, default=10)
    parser.add_argument("--lightrag_chunk_top_k", type=int, default=5)
    parser.add_argument("--lightrag_max_entity_tokens", type=int, default=600)
    parser.add_argument("--lightrag_max_relation_tokens", type=int, default=600)
    parser.add_argument("--lightrag_max_total_tokens", type=int, default=1500)
    parser.add_argument("--lightrag_embedding_model", type=str, default=DEFAULT_EMBEDDING_MODEL)
    parser.add_argument("--tokenizer_model", type=str, default=None, help="Optional HF tokenizer name/path for exact token-length percentiles")
    parser.add_argument("--dry_run", action="store_true", help="Synthesize deterministic simulated contexts if --contexts_path does not exist")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    load_hf_token(login_hub=bool(args.collect_contexts and not args.dry_run))
    include_candidate_hint = bool(args.include_candidate_hint and not args.no_candidate_hint)

    print("=" * 80)
    print(" RAFT Dataset Builder (SFT Scope — Zero-Leakage 60 / 25 / 15)")
    print(f" Train Path:      {args.train_path}")
    print(f" KB Path:         {args.kb_path}")
    print(f" Test Path:       {args.test_path} (leakage assertion only)")
    print(f" Contexts Path:   {args.contexts_path}")
    print(f" Output Path:     {args.output_path}")
    print(f" Stats Path:      {args.stats_path}")
    print(f" Ratios (A/B/C):  {args.bucket_a_ratio:.2f} / {args.bucket_b_ratio:.2f} / {args.bucket_c_ratio:.2f}")
    print(f" Candidate Hint:  {include_candidate_hint}")
    print(f" Dry Run:         {args.dry_run}")
    print("=" * 80)

    train_raw = _read_jsonl(args.train_path)
    test_raw = _read_jsonl(args.test_path)
    kb_raw = _read_jsonl(args.kb_path)

    leakage_report = verify_zero_leakage(train_raw, test_raw, kb_raw)
    print(
        f"[OK] Zero-leakage check passed: "
        f"train={leakage_report['train_unique_case_ids']}, "
        f"test={leakage_report['test_unique_case_ids']}, "
        f"kb={leakage_report['kb_unique_case_ids']}, "
        f"train&test={leakage_report['train_test_overlap']}, "
        f"train&kb={leakage_report['train_kb_overlap']}"
    )

    train_cases = load_cases_from_source(args.train_path)
    print(f"Loaded {len(train_cases)} valid training cases from '{args.train_path}'.")

    context_cache = load_context_cache(args.contexts_path)
    used_simulated = False

    if len(context_cache) == 0 and args.dry_run:
        from hybrid_eval.lightrag_retriever import build_simulated_rag_contexts

        print("[DRY RUN] No cached train contexts found; generating deterministic simulated contexts in memory...")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_cache = os.path.join(tmpdir, "sim_train_contexts.jsonl")
            build_simulated_rag_contexts(
                test_cases=train_cases,
                working_dir=args.lightrag_working_dir,
                mode=args.lightrag_mode,
                top_k=args.lightrag_top_k,
                chunk_top_k=args.lightrag_chunk_top_k,
                max_entity_tokens=args.lightrag_max_entity_tokens,
                max_relation_tokens=args.lightrag_max_relation_tokens,
                max_total_tokens=args.lightrag_max_total_tokens,
                embedding_model=args.lightrag_embedding_model,
                cache_path=tmp_cache,
            )
            context_cache = load_context_cache(tmp_cache)
        used_simulated = True
    elif args.collect_contexts:
        context_cache = collect_missing_lightrag_contexts(
            train_cases=train_cases,
            contexts_path=args.contexts_path,
            base_model=args.base_model,
            working_dir=args.lightrag_working_dir,
            mode=args.lightrag_mode,
            top_k=args.lightrag_top_k,
            chunk_top_k=args.lightrag_chunk_top_k,
            max_entity_tokens=args.lightrag_max_entity_tokens,
            max_relation_tokens=args.lightrag_max_relation_tokens,
            max_total_tokens=args.lightrag_max_total_tokens,
            embedding_model=args.lightrag_embedding_model,
        )
    elif len(context_cache) == 0:
        raise FileNotFoundError(
            f"No cached LightRAG contexts found at '{args.contexts_path}'. "
            f"Run with --collect_contexts on GPU (or --dry_run for simulated testing)."
        )

    print(f"Loaded {len(context_cache)} LightRAG context record(s).")

    raft_rows, stats = build_raft_records(
        train_cases=train_cases,
        kb_records=kb_raw,
        context_cache=context_cache,
        bucket_ratios=(args.bucket_a_ratio, args.bucket_b_ratio, args.bucket_c_ratio),
        oracle_max_chars=args.oracle_max_chars,
        seed=args.seed,
        include_candidate_hint=include_candidate_hint,
        confusion_top_k=args.confusion_top_k,
        use_retrieval_contexts_for_confusion=not used_simulated,
    )

    length_diag = compute_length_diagnostics(raft_rows, tokenizer_model=args.tokenizer_model)

    # Re-verify zero leakage on final output rows before writing
    verify_zero_leakage(raft_rows, test_raw, kb_raw)

    os.makedirs(os.path.dirname(os.path.abspath(args.output_path)), exist_ok=True)
    with open(args.output_path, "w", encoding="utf-8") as f:
        for row in raft_rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    summary = {
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "train_path": args.train_path,
        "kb_path": args.kb_path,
        "test_path": args.test_path,
        "contexts_path": args.contexts_path,
        "output_path": args.output_path,
        "used_simulated_contexts": used_simulated,
        "include_candidate_hint": include_candidate_hint,
        "seed": args.seed,
        "oracle_max_chars": args.oracle_max_chars,
        "leakage_checks": leakage_report,
        "length_diagnostics": length_diag,
        **stats,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.stats_path)), exist_ok=True)
    with open(args.stats_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    print("\n--- RAFT Dataset Summary ---")
    print(f"Total records: {summary['total_records']}")
    for b in (BUCKET_A, BUCKET_B, BUCKET_C):
        cnt = summary["bucket_counts"].get(b, 0)
        shr = summary["bucket_shares"].get(b, 0.0) * 100
        print(f"  {b:28s}: {cnt:4d} ({shr:5.1f}%)")
    print("Context sources:")
    for src, cnt in sorted(summary["context_source_counts"].items()):
        print(f"  {src:30s}: {cnt:4d}")
    print(
        f"Content hit/miss: hits={summary['content_hit_count']}, misses={summary['content_miss_count']} | "
        f"recall@5 discrepancies: false_hits={summary['ir_recall5_false_hits']}, "
        f"false_misses={summary['ir_recall5_false_misses']}"
    )
    print(f"Bucket B target-disease text leaks: {summary['bucket_b_target_disease_text_leaks']}")
    print(f"Est. tokens (chars/4): {length_diag['estimated_token_lengths_chars_div_4']}")
    if "exact_token_lengths" in length_diag:
        print(f"Exact tokens ({args.tokenizer_model}): {length_diag['exact_token_lengths']}")
    print(f"\n[SUCCESS] Saved RAFT dataset to: {args.output_path}")
    print(f"[SUCCESS] Saved summary stats to: {args.stats_path}")


if __name__ == "__main__":
    main()
