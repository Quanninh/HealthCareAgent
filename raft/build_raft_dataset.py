"""Build the SFT-side RAFT training dataset from `dataset/finetune.jsonl` and LightRAG contexts.

Migrated to the 4-field clinical JSON dataset (`medgemma2_26b_4fields`):
- Uses 100% of `dataset/finetune.jsonl` (2,067 records: `train_rag` + `multi_mismatch`).
- Never touches `dataset/test.jsonl` except for zero-leakage assertions.
- Stratifies 60 / 25 / 15 RAFT buckets by `(split, data_sufficiency)`.
- Uses open-world diagnosis matching (`core.evaluation.json_validator`) for hit/miss
  detection, Bucket A KB oracle matching (graceful fallback when no KB match exists),
  and Bucket B hard-negative distractor selection (prioritizing `less_likely` /
  `must_not_miss` differentials while asserting zero overlap with `working_diagnoses`).
"""

import argparse
import json
import math
import os
import random
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.config import (
    DEFAULT_KB_FILE,
    DEFAULT_TEST_FILE,
    DEFAULT_TRAIN_FILE,
    load_hf_token,
)
from core.dataset import (
    assert_zero_leakage,
    load_cases_from_source,
    read_jsonl,
    write_jsonl,
)
from core.diagnostics import compute_length_diagnostics as _shared_length_diagnostics
from core.diagnostics import compute_percentiles
from core.evaluation.json_validator import (
    compute_diagnosis_overlap,
    context_mentions_any_diagnosis,
    extract_working_diagnoses,
    normalize_diagnosis_text,
)
from core.modeling import build_4bit_bnb_config
from core.prompts import build_clinical_messages

DEFAULT_CONTEXTS_PATH = "dataset/raft_dataset/finetune_lightrag_contexts.jsonl"
DEFAULT_OUTPUT_PATH = "dataset/raft_dataset/train_raft.jsonl"
DEFAULT_STATS_PATH = "dataset/raft_dataset/raft_dataset_summary.json"
DEFAULT_LIGHTRAG_WORKING_DIR = "lightrag_rag_kb_wd"
DEFAULT_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

BUCKET_A = "A_hit_oracle_distractor"
BUCKET_B = "B_distractor_only"
BUCKET_C = "C_no_rag"

_LIGHTRAG_REL_BLOCK_RE = re.compile(
    r"(Knowledge Graph Data \(Relationship\):\s*```json\s*)(.*?)(\s*```)",
    re.DOTALL,
)


def _extract_case_id(rec: Dict[str, Any]) -> str:
    return str(rec.get("case_id") or rec.get("document_id") or rec.get("pair_id") or "").strip()


def load_context_cache(cache_path: Optional[str]) -> Dict[str, Dict[str, Any]]:
    """Loads cached LightRAG retrieval records indexed by `case_id` (and `pair_id` alias)."""
    cached: Dict[str, Dict[str, Any]] = {}
    if not cache_path or not os.path.isfile(cache_path):
        return cached
    for rec in read_jsonl(cache_path):
        if not isinstance(rec, dict):
            continue
        cid = _extract_case_id(rec)
        if cid:
            cached[cid] = rec
        pid = str(rec.get("pair_id") or "").strip()
        if pid and pid not in cached:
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

    assert_zero_leakage(train_case_ids, test_case_ids, context="raft_train_vs_test")
    assert_zero_leakage(train_case_ids, kb_case_ids, context="raft_train_vs_kb")

    return {
        "train_unique_case_ids": len(train_case_ids),
        "test_unique_case_ids": len(test_case_ids),
        "kb_unique_case_ids": len(kb_case_ids),
        "train_test_overlap": 0,
        "train_kb_overlap": 0,
    }


def _extract_differential_candidates(item: Dict[str, Any]) -> List[str]:
    """Extracts `less_likely` and `must_not_miss` differential terms for hard-negative mining."""
    out = item.get("output")
    if not isinstance(out, dict):
        return []
    diff = out.get("differential")
    if not isinstance(diff, dict):
        return []
    cands: List[str] = []
    for key in ("less_likely", "must_not_miss"):
        vals = diff.get(key)
        if isinstance(vals, list):
            for v in vals:
                s = str(v or "").strip()
                if s and s not in cands:
                    cands.append(s)
    return cands


def _build_oracle_body(kb_rec: Dict[str, Any], max_chars: int = 1200) -> str:
    """
    Builds a concise clinical reference snippet from a 4-field KB record
    (`input`, `output.problem_representation`, `output.decision.working_diagnoses`),
    falling back to legacy `retrieval_context` / `gold_diagnosis` if present.
    """
    out = kb_rec.get("output")
    if isinstance(out, dict):
        prob_rep = str(out.get("problem_representation") or "").strip()
        wds = extract_working_diagnoses(out)
        diag_line = f"Working Diagnoses: {'; '.join(wds)}" if wds else ""
        rec_input = str(kb_rec.get("input") or "").strip()
        summary_parts = [p for p in (prob_rep, diag_line) if p]
        summary = "\n".join(summary_parts).strip()

        budget = max(120, max_chars)
        if summary and rec_input:
            if len(summary) <= budget - 200:
                in_budget = max(60, budget - len(summary) - 6)
                clipped_in = (
                    rec_input[:in_budget].rstrip() + "..."
                    if len(rec_input) > in_budget
                    else rec_input
                )
                return f"{clipped_in}\n{summary}"
            return summary[: budget - 3].rstrip() + "..." if len(summary) > budget else summary
        body = summary or rec_input
        return body[: budget - 3].rstrip() + "..." if len(body) > budget else body

    # Legacy KB fallback
    retrieval_ctx = str(kb_rec.get("retrieval_context") or "").strip()
    gold_diag = str(kb_rec.get("gold_diagnosis") or "").strip()
    body = "\n".join(p for p in (retrieval_ctx, gold_diag) if p).strip()
    budget = max(120, max_chars)
    if len(body) > budget:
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
    and at a randomized position. Uses primary diagnosis from `output.decision.working_diagnoses`
    for the LightRAG relationship JSON `entity1` field.
    """
    wds = extract_working_diagnoses(kb_rec.get("output"))
    primary_diag = wds[0] if wds else str(kb_rec.get("target_disease") or "Clinical Diagnosis").strip()
    body = _build_oracle_body(kb_rec, max_chars=max_chars)
    cleaned_ctx = str(raw_ctx or "").strip()

    if cleaned_ctx:
        match = _LIGHTRAG_REL_BLOCK_RE.search(cleaned_ctx)
        if match:
            oracle_entry = json.dumps(
                {
                    "entity1": primary_diag,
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
) -> List[Tuple[List[str], Dict[str, Any]]]:
    """
    Builds an open-world KB oracle list of `(working_diagnoses, kb_rec)` pairs.
    Never raises on missing closed-set disease labels; handles interim KBs gracefully.
    """
    indexed: List[Tuple[List[str], Dict[str, Any]]] = []
    for rec in kb_records:
        if not isinstance(rec, dict):
            continue
        wds = extract_working_diagnoses(rec.get("output"))
        if not wds and rec.get("target_disease"):
            wds = [str(rec["target_disease"]).strip()]
        if wds:
            indexed.append((wds, rec))
    return indexed


def find_matching_kb_oracles(
    working_diagnoses: Sequence[str],
    kb_index: Sequence[Tuple[List[str], Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    """Returns KB records whose `working_diagnoses` overlap with the case's `working_diagnoses`."""
    if not working_diagnoses or not kb_index:
        return []
    matches: List[Dict[str, Any]] = []
    for kb_wds, kb_rec in kb_index:
        if compute_diagnosis_overlap(working_diagnoses, kb_wds)["has_overlap"]:
            matches.append(kb_rec)
    return matches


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
    """Allocates `(n_a, n_b, n_c)` per stratum so global totals match `ratios` closely."""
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

    for key, fracs in frac_info:
        rem = stratum_sizes[key] - sum(allocs[key])
        if rem > 0:
            order = sorted(range(3), key=lambda i: (fracs[i], rng.random()), reverse=True)
            for i in order[:rem]:
                allocs[key][i] += 1

    current_global = [sum(allocs[k][i] for k in allocs) for i in range(3)]
    for over_idx in range(3):
        while current_global[over_idx] > target_global[over_idx]:
            under_candidates = [u for u in range(3) if current_global[u] < target_global[u]]
            if not under_candidates:
                break
            under_idx = under_candidates[0]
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
    working_diagnoses: Sequence[str],
    context_pool: Sequence[Dict[str, Any]],
    rng: random.Random,
    differential_candidates: Optional[Sequence[str]] = None,
    exclude_case_id: Optional[str] = None,
) -> Tuple[str, Optional[str]]:
    """
    Selects a cached context from `context_pool` that does NOT mention any diagnosis
    in `working_diagnoses`. Prioritizes hard-negative contexts that mention a condition
    in `differential_candidates` (`less_likely` / `must_not_miss`).
    Returns `(context_str, source_case_id)`.
    """
    clean_pool: List[Tuple[str, str]] = []
    preferred_pool: List[Tuple[str, str]] = []
    diff_cands = [str(d).strip() for d in (differential_candidates or []) if str(d).strip()]

    # Sample up to 250 random candidates if pool is very large to keep O(N) fast
    pool_to_scan = list(context_pool)
    if len(pool_to_scan) > 250:
        pool_to_scan = rng.sample(pool_to_scan, 250)

    for rec in pool_to_scan:
        cid = _extract_case_id(rec)
        if exclude_case_id and cid == exclude_case_id:
            continue
        ctx_str = str(rec.get("retrieved_context") or "").strip()
        if not ctx_str:
            continue
        if working_diagnoses and context_mentions_any_diagnosis(ctx_str, working_diagnoses):
            continue
        clean_pool.append((ctx_str, cid))
        if diff_cands and context_mentions_any_diagnosis(ctx_str, diff_cands):
            preferred_pool.append((ctx_str, cid))

    if preferred_pool:
        return rng.choice(preferred_pool)
    if clean_pool:
        return rng.choice(clean_pool)

    # Full scan fallback if random sample missed clean entries
    for rec in context_pool:
        cid = _extract_case_id(rec)
        if exclude_case_id and cid == exclude_case_id:
            continue
        ctx_str = str(rec.get("retrieved_context") or "").strip()
        if not ctx_str:
            continue
        if working_diagnoses and context_mentions_any_diagnosis(ctx_str, working_diagnoses):
            continue
        return ctx_str, cid

    raise ValueError(
        f"No clean disjoint distractor context available for working_diagnoses={list(working_diagnoses)!r}"
    )


def compute_length_diagnostics(
    rows: Sequence[Dict[str, Any]],
    tokenizer_model: Optional[str] = None,
) -> Dict[str, Any]:
    """Computes token length percentiles and >4096 / >6144 overflow counts."""
    tokenizer = None
    tok_err = None
    if tokenizer_model:
        try:
            from transformers import AutoTokenizer
            tokenizer = AutoTokenizer.from_pretrained(tokenizer_model)
        except Exception as e:
            tok_err = str(e)

    diag = _shared_length_diagnostics(rows, thresholds=(4096, 6144), tokenizer=tokenizer)
    if tokenizer_model:
        diag["tokenizer_model"] = tokenizer_model
    if tok_err:
        diag["tokenizer_error"] = tok_err
    return diag


def _synthesize_dry_run_contexts(
    train_cases: Sequence[Dict[str, Any]],
    kb_records: Sequence[Dict[str, Any]],
    seed: int = 42,
) -> Dict[str, Dict[str, Any]]:
    """
    Synthesizes deterministic simulated LightRAG contexts in memory for `--dry_run`
    without touching LightRAG internals. ~40% mention a case's working diagnosis (hit),
    ~60% reference a different historical case (miss).
    """
    rng = random.Random(seed)
    kb_bodies = [
        (extract_working_diagnoses(r.get("output")), _build_oracle_body(r, max_chars=400))
        for r in kb_records
        if isinstance(r, dict)
    ]
    fallback_diags = [
        c["working_diagnoses"][0]
        for c in train_cases[:200]
        if c.get("working_diagnoses")
    ] or ["Infectious Disease"]

    cache: Dict[str, Dict[str, Any]] = {}
    for idx, item in enumerate(train_cases):
        cid = item["case_id"]
        wds = item.get("working_diagnoses") or []
        is_hit = (idx % 5) in (0, 1) and bool(wds)
        if is_hit:
            ctx = f"[Simulated LightRAG Context #{idx}] Historical reference discussing {wds[0]}."
        else:
            other_diag = fallback_diags[(idx + 7) % len(fallback_diags)]
            if wds and normalize_diagnosis_text(other_diag) == normalize_diagnosis_text(wds[0]):
                other_diag = "Unrelated historical condition"
            kb_snip = kb_bodies[idx % len(kb_bodies)][1] if kb_bodies else ""
            if kb_snip and (not wds or not context_mentions_any_diagnosis(kb_snip, wds)):
                ctx = f"[Simulated LightRAG Context #{idx}]\n{kb_snip}"
            else:
                ctx = f"[Simulated LightRAG Context #{idx}] Historical case discussing {other_diag}."
        cache[cid] = {
            "case_id": cid,
            "pair_id": cid,
            "retrieved_context": ctx,
            "ir_metrics": {"recall@5": 1.0 if is_hit else 0.0},
        }
    return cache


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
    missing = [c for c in train_cases if _extract_case_id(c) not in existing]
    if not missing:
        print(f"All {len(train_cases)} train case_ids are already cached in '{contexts_path}'. Skipping LLM load.")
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


def _build_output_row(
    item: Dict[str, Any],
    bucket: str,
    source: str,
    retrieved_context: str,
    ir_metrics: Dict[str, Any],
    distractor_source_case_id: Optional[str] = None,
) -> Dict[str, Any]:
    clinical_presentation = item["clinical_presentation"]
    target_output = item["target_output"]

    messages = build_clinical_messages(
        clinical_findings=clinical_presentation,
        retrieved_context=retrieved_context if retrieved_context else None,
        target_output=target_output,
    )

    row: Dict[str, Any] = {
        "case_id": item["case_id"],
        "split": item.get("split") or "train_rag",
        "data_sufficiency": item.get("data_sufficiency") or "",
        "uncertainty": item.get("uncertainty") or "",
        "working_diagnoses": item.get("working_diagnoses") or [],
        "raft_bucket": bucket,
        "raft_context_source": source,
        "retrieved_context": retrieved_context,
        "retrieved_context_chars": len(retrieved_context),
        "ir_metrics": ir_metrics,
        "input": clinical_presentation,
        "messages": messages,
    }
    if distractor_source_case_id:
        row["distractor_source_case_id"] = distractor_source_case_id
    return row


def build_raft_records(
    train_cases: Sequence[Dict[str, Any]],
    kb_records: Sequence[Dict[str, Any]],
    context_cache: Dict[str, Dict[str, Any]],
    bucket_ratios: Tuple[float, float, float] = (0.60, 0.25, 0.15),
    oracle_max_chars: int = 1200,
    seed: int = 42,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Assigns all training cases into stratified 60/25/15 RAFT buckets and builds ChatML rows."""
    rng = random.Random(seed)
    kb_index = build_kb_oracle_index(kb_records)

    non_empty_context_pool = [
        rec for rec in context_cache.values()
        if str(rec.get("retrieved_context") or "").strip()
    ]

    # Stratify by (split, data_sufficiency)
    strata: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for item in train_cases:
        sp = str(item.get("split") or "train_rag").strip()
        suff = str(item.get("data_sufficiency") or "sufficient").strip()
        strata[(sp, suff)].append(item)

    stratum_sizes = {k: len(v) for k, v in strata.items()}
    stratum_allocs = allocate_stratum_buckets(stratum_sizes, bucket_ratios, rng)

    output_rows: List[Dict[str, Any]] = []
    bucket_counts: Counter = Counter()
    source_counts: Counter = Counter()
    split_counts: Counter = Counter()
    sufficiency_counts: Counter = Counter()
    missing_ctx_count = 0
    content_hit_count = 0
    content_miss_count = 0
    bucket_b_leaks = 0

    for key in sorted(strata.keys()):
        items = list(strata[key])
        n_a, n_b, n_c = stratum_allocs[key]

        hits: List[Dict[str, Any]] = []
        misses: List[Dict[str, Any]] = []
        for it in items:
            cid = _extract_case_id(it)
            ctx_rec = context_cache.get(cid)
            if ctx_rec is None:
                missing_ctx_count += 1
                content_miss_count += 1
                misses.append(it)
                continue
            raw_ctx = str(ctx_rec.get("retrieved_context") or "").strip()
            wds = it.get("working_diagnoses") or []
            is_hit = bool(raw_ctx and wds and context_mentions_any_diagnosis(raw_ctx, wds))
            if is_hit:
                content_hit_count += 1
                hits.append(it)
            else:
                content_miss_count += 1
                misses.append(it)

        rng.shuffle(hits)
        rng.shuffle(misses)

        # Bucket A: prioritize real LightRAG hits; fill shortfall from misses (+ KB oracle when available)
        a_items: List[Tuple[Dict[str, Any], bool]] = []
        take_hits = min(n_a, len(hits))
        a_items.extend((it, True) for it in hits[:take_hits])
        rem_hits = hits[take_hits:]

        rem_a = n_a - len(a_items)
        take_miss_for_a = min(rem_a, len(misses))
        a_items.extend((it, False) for it in misses[:take_miss_for_a])
        rem_misses = misses[take_miss_for_a:]

        # Bucket B: prioritize remaining real misses; fill shortfall by disjoint distractor swap
        b_items: List[Tuple[Dict[str, Any], bool]] = []
        take_miss_for_b = min(n_b, len(rem_misses))
        b_items.extend((it, True) for it in rem_misses[:take_miss_for_b])
        rem_misses = rem_misses[take_miss_for_b:]

        rem_b = n_b - len(b_items)
        take_hits_for_b = min(rem_b, len(rem_hits))
        b_items.extend((it, False) for it in rem_hits[:take_hits_for_b])
        rem_hits = rem_hits[take_hits_for_b:]

        # Bucket C: remaining items (no-RAG)
        c_items = rem_hits + rem_misses
        assert len(a_items) == n_a and len(b_items) == n_b and len(c_items) == n_c, (
            f"Bucket allocation mismatch for stratum {key}: "
            f"got ({len(a_items)}, {len(b_items)}, {len(c_items)}), expected ({n_a}, {n_b}, {n_c})"
        )

        # Materialize Bucket A
        for it, is_hit in a_items:
            cid = _extract_case_id(it)
            ctx_rec = context_cache.get(cid) or {}
            raw_ctx = str(ctx_rec.get("retrieved_context") or "").strip()
            ir_metrics = ctx_rec.get("ir_metrics") or {}
            wds = it.get("working_diagnoses") or []

            if is_hit:
                final_ctx = raw_ctx
                source = "real_lightrag_hit"
            else:
                matching_oracles = find_matching_kb_oracles(wds, kb_index)
                if matching_oracles:
                    final_ctx = inject_oracle_into_context(
                        raw_ctx=raw_ctx,
                        kb_rec=rng.choice(matching_oracles),
                        rng=rng,
                        max_chars=oracle_max_chars,
                    )
                    source = "oracle_plus_lightrag_miss"
                elif raw_ctx:
                    final_ctx = raw_ctx
                    source = "lightrag_miss_no_kb_oracle"
                else:
                    final_ctx = ""
                    source = "empty_no_kb_oracle"

            row = _build_output_row(
                item=it,
                bucket=BUCKET_A,
                source=source,
                retrieved_context=final_ctx,
                ir_metrics=ir_metrics,
            )
            output_rows.append(row)
            bucket_counts[BUCKET_A] += 1
            source_counts[source] += 1
            split_counts[row["split"]] += 1
            sufficiency_counts[row["data_sufficiency"]] += 1

        # Materialize Bucket B
        for it, is_real_miss in b_items:
            cid = _extract_case_id(it)
            ctx_rec = context_cache.get(cid) or {}
            raw_ctx = str(ctx_rec.get("retrieved_context") or "").strip()
            ir_metrics = ctx_rec.get("ir_metrics") or {}
            wds = it.get("working_diagnoses") or []
            diff_cands = _extract_differential_candidates(it)

            swap_src_cid: Optional[str] = None
            if is_real_miss and raw_ctx and (not wds or not context_mentions_any_diagnosis(raw_ctx, wds)):
                final_ctx = raw_ctx
                source = "real_lightrag_miss"
            else:
                final_ctx, swap_src_cid = pick_distractor_context(
                    working_diagnoses=wds,
                    context_pool=non_empty_context_pool,
                    rng=rng,
                    differential_candidates=diff_cands,
                    exclude_case_id=cid,
                )
                source = "swapped_disjoint_distractor"

            if wds and context_mentions_any_diagnosis(final_ctx, wds):
                bucket_b_leaks += 1
                raise AssertionError(
                    f"Bucket B distractor leaked working_diagnoses={wds!r} for case_id={cid}"
                )

            row = _build_output_row(
                item=it,
                bucket=BUCKET_B,
                source=source,
                retrieved_context=final_ctx,
                ir_metrics=ir_metrics,
                distractor_source_case_id=swap_src_cid,
            )
            output_rows.append(row)
            bucket_counts[BUCKET_B] += 1
            source_counts[source] += 1
            split_counts[row["split"]] += 1
            sufficiency_counts[row["data_sufficiency"]] += 1

        # Materialize Bucket C
        for it in c_items:
            cid = _extract_case_id(it)
            ctx_rec = context_cache.get(cid) or {}
            ir_metrics = ctx_rec.get("ir_metrics") or {}
            row = _build_output_row(
                item=it,
                bucket=BUCKET_C,
                source="empty_no_rag",
                retrieved_context="",
                ir_metrics=ir_metrics,
            )
            output_rows.append(row)
            bucket_counts[BUCKET_C] += 1
            source_counts["empty_no_rag"] += 1
            split_counts[row["split"]] += 1
            sufficiency_counts[row["data_sufficiency"]] += 1

    rng.shuffle(output_rows)

    n_total = len(output_rows)
    stats = {
        "total_records": n_total,
        "missing_from_context_cache": missing_ctx_count,
        "content_hit_count": content_hit_count,
        "content_miss_count": content_miss_count,
        "bucket_b_working_diagnosis_leaks": bucket_b_leaks,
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
        "split_counts": dict(split_counts),
        "data_sufficiency_counts": dict(sufficiency_counts),
        "kb_oracle_pool_size": len(kb_index),
    }
    return output_rows, stats


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build SFT-side RAFT training dataset (60/25/15) from dataset/finetune.jsonl and LightRAG contexts."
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
    parser.add_argument("--seed", type=int, default=42)

    # Black-box LightRAG collection flags (optional; skipped when all case_ids are cached)
    parser.add_argument("--collect_contexts", action="store_true", help="Run read-only LightRAG retriever for uncached train case_ids")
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

    print("=" * 80)
    print(" RAFT Dataset Builder (4-Field JSON — Zero-Leakage 60 / 25 / 15)")
    print(f" Train Path:      {args.train_path}")
    print(f" KB Path:         {args.kb_path}")
    print(f" Test Path:       {args.test_path} (leakage assertion only)")
    print(f" Contexts Path:   {args.contexts_path}")
    print(f" Output Path:     {args.output_path}")
    print(f" Stats Path:      {args.stats_path}")
    print(f" Ratios (A/B/C):  {args.bucket_a_ratio:.2f} / {args.bucket_b_ratio:.2f} / {args.bucket_c_ratio:.2f}")
    print(f" Dry Run:         {args.dry_run}")
    print("=" * 80)

    train_raw = read_jsonl(args.train_path)
    test_raw = read_jsonl(args.test_path)
    kb_raw = read_jsonl(args.kb_path)

    leakage_report = verify_zero_leakage(train_raw, test_raw, kb_raw)
    print(
        f"[OK] Zero-leakage check passed: "
        f"train={leakage_report['train_unique_case_ids']}, "
        f"test={leakage_report['test_unique_case_ids']}, "
        f"kb={leakage_report['kb_unique_case_ids']}, "
        f"train&test=0, train&kb=0"
    )

    train_cases = load_cases_from_source(args.train_path)
    print(f"Loaded {len(train_cases)} valid 4-field training cases from '{args.train_path}'.")

    context_cache = load_context_cache(args.contexts_path)
    used_simulated = False

    if len(context_cache) == 0 and args.dry_run:
        print("[DRY RUN] No cached train contexts found; generating deterministic simulated contexts in memory...")
        context_cache = _synthesize_dry_run_contexts(train_cases, kb_raw, seed=args.seed)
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
    )

    length_diag = compute_length_diagnostics(raft_rows, tokenizer_model=args.tokenizer_model)

    # Re-verify zero leakage on final output rows before writing
    verify_zero_leakage(raft_rows, test_raw, kb_raw)

    write_jsonl(args.output_path, raft_rows)

    summary = {
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "train_path": args.train_path,
        "kb_path": args.kb_path,
        "test_path": args.test_path,
        "contexts_path": args.contexts_path,
        "output_path": args.output_path,
        "used_simulated_contexts": used_simulated,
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
    print(f"Splits:           {summary['split_counts']}")
    print(f"Data Sufficiency: {summary['data_sufficiency_counts']}")
    print(f"Bucket B leaks:   {summary['bucket_b_working_diagnosis_leaks']}")
    print(f"Token lengths ({length_diag['mode']}): total={length_diag['total_tokens']} | exceed={length_diag['exceed_thresholds']}")
    print(f"\n[SUCCESS] Saved RAFT dataset to: {args.output_path}")
    print(f"[SUCCESS] Saved summary stats to: {args.stats_path}")


if __name__ == "__main__":
    main()
