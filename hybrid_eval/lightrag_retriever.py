"""LightRAG context retriever with shared HF model reuse, IR metrics, and JSONL caching."""

import asyncio
import gc
import json
import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

DEFAULT_LIGHTRAG_WORKING_DIR = "lightrag_rag_kb_wd"
DEFAULT_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"

# Disease alias table matching lightRAG.py / evaluate_hybrid.py for retrieval IR metrics.
_DISEASE_ALIASES: Dict[str, Tuple[List[str], List[str]]] = {
    "hiv_aids": (["hiv", "aids", "human immunodeficiency virus", "acquired immunodeficiency syndrome"], []),
    "covid-19": (["covid-19", "covid 19", "covid19", "sars-cov-2"], []),
    "covid 19": (["covid-19", "covid 19", "covid19", "sars-cov-2"], []),
    "aspergillosis": (["aspergillosis", "aspergillus"], []),
    "brucellosis": (["brucellosis", "brucella"], []),
    "cryptococcosis": (["cryptococcosis", "cryptococcus", "cryptococcal"], []),
    "cytomegalovirus": (["cytomegalovirus"], [r"\bcmv\b"]),
    "echinococcosis": (["echinococcosis", "echinococcus", "hydatid"], []),
    "histoplasmosis": (["histoplasmosis", "histoplasma"], []),
    "leishmaniasis": (["leishmaniasis", "leishmania"], []),
    "leprosy": (["leprosy", "hansen", "mycobacterium leprae"], []),
    "malaria": (["malaria", "plasmodium"], []),
    "neurocysticercosis": (["neurocysticercosis", "cysticercosis", "taenia solium"], []),
    "nocardiosis": (["nocardiosis", "nocardia"], []),
    "pneumocystis": (["pneumocystis"], [r"\bpjp\b", r"\bpcp\b"]),
    "syphilis": (["syphilis", "treponema pallidum", "neurosyphilis"], []),
    "tuberculosis": (["tuberculosis", "mycobacterium tuberculosis"], [r"\btb\b"]),
    "cholera": (["cholera", "vibrio cholerae"], []),
    "ebola_filovirus": (["ebola", "filovirus"], []),
    "yellow_fever": (["yellow fever"], []),
    "dengue": (["dengue"], []),
    "rabies": (["rabies"], []),
}


def _disease_search_terms(target_disease: str) -> Tuple[List[str], List[str]]:
    raw = (target_disease or "").lower().strip()
    if not raw:
        return [], []

    sub_terms = [raw]
    for variant in (
        raw.replace("_", " "),
        raw.replace("_", "/"),
        raw.replace("-", " "),
        raw.replace("_", " ").replace("-", " "),
    ):
        if variant and variant not in sub_terms:
            sub_terms.append(variant)

    regex_terms: List[str] = []
    alias_key = raw.replace(" ", "_")
    for key in (raw, alias_key):
        if key in _DISEASE_ALIASES:
            extra_sub, extra_rx = _DISEASE_ALIASES[key]
            for term in extra_sub:
                if term not in sub_terms:
                    sub_terms.append(term)
            for rx in extra_rx:
                if rx not in regex_terms:
                    regex_terms.append(rx)
    return sub_terms, regex_terms


def compute_retrieval_ir_metrics(
    retrieved_chunks: List[Dict[str, Any]],
    target_disease: str,
    case_id: str,
    k_list: Sequence[int] = (1, 3, 5),
) -> Dict[str, float]:
    """Compute Recall@k and MRR@k against retrieved vector chunks."""
    hits: List[bool] = []
    sub_terms, regex_terms = _disease_search_terms(target_disease)
    case_id_lower = (case_id or "").lower().strip()

    for chunk in retrieved_chunks:
        content = str(chunk.get("content", chunk.get("text", ""))).lower()
        doc_id = str(chunk.get("full_doc_id", "")).lower()
        disease_hit = any(t in content for t in sub_terms) or any(
            re.search(rx, content) for rx in regex_terms
        )
        case_hit = bool(case_id_lower) and (
            (case_id_lower in content) or (case_id_lower in doc_id)
        )
        hits.append(bool(disease_hit or case_hit))

    metrics: Dict[str, float] = {}
    for k in k_list:
        sub_hits = hits[:k]
        metrics[f"recall@{k}"] = 1.0 if any(sub_hits) else 0.0
        mrr = 0.0
        for rank, hit in enumerate(sub_hits, start=1):
            if hit:
                mrr = 1.0 / rank
                break
        metrics[f"mrr@{k}"] = mrr
    return metrics


def _make_hf_llm_func(model, tokenizer, max_new_tokens: int = 512) -> Callable[..., Any]:
    """Wrap an already-loaded Hugging Face CausalLM as an async LightRAG LLM function."""
    import torch

    model_lock = asyncio.Lock()

    async def hf_llm_func(
        prompt: str,
        system_prompt: Optional[str] = None,
        history_messages: Optional[List[Dict[str, str]]] = None,
        keyword_extraction: bool = False,
        **kwargs,
    ) -> str:
        messages: List[Dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        else:
            messages.append({
                "role": "system",
                "content": (
                    "You are an expert medical AI assistant helping with clinical "
                    "knowledge graph keyword extraction and retrieval."
                ),
            })
        if history_messages:
            messages.extend(history_messages)
        messages.append({"role": "user", "content": prompt})

        formatted_prompt = tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        device = model.device if hasattr(model, "device") else "cuda"
        inputs = tokenizer(formatted_prompt, return_tensors="pt").to(device)
        tok_limit = int(kwargs.get("max_tokens") or max_new_tokens)

        if hasattr(model, "config"):
            model.config.use_cache = True
        if hasattr(model, "generation_config") and model.generation_config is not None:
            model.generation_config.max_length = None

        def _generate() -> str:
            with torch.no_grad():
                outputs = model.generate(
                    **inputs,
                    max_new_tokens=tok_limit,
                    do_sample=False,
                    pad_token_id=tokenizer.eos_token_id,
                    use_cache=True,
                )
            gen_ids = outputs[0][inputs["input_ids"].shape[1]:]
            return tokenizer.decode(gen_ids, skip_special_tokens=True).strip()

        async with model_lock:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(None, _generate)

    return hf_llm_func


def _load_cache(cache_path: Optional[str]) -> Dict[str, Dict[str, Any]]:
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
                pid = str(rec.get("pair_id") or "")
                if pid:
                    cached[pid] = rec
            except json.JSONDecodeError:
                continue
    return cached


def _aggregate_retrieval_summary(
    records: List[Dict[str, Any]],
    working_dir: str,
    mode: str,
    top_k: int,
    chunk_top_k: int,
    max_entity_tokens: int,
    max_relation_tokens: int,
    max_total_tokens: int,
    embedding_model: str,
    cache_path: Optional[str],
) -> Dict[str, Any]:
    n = len(records)
    if n == 0:
        return {
            "total_cases": 0,
            "working_dir": str(working_dir),
            "mode": mode,
            "top_k": top_k,
            "chunk_top_k": chunk_top_k,
            "max_entity_tokens": max_entity_tokens,
            "max_relation_tokens": max_relation_tokens,
            "max_total_tokens": max_total_tokens,
            "embedding_model": embedding_model,
            "cache_path": cache_path,
            "avg_context_chars": 0.0,
            "non_empty_context_rate": 0.0,
            "recall@1": 0.0,
            "recall@3": 0.0,
            "recall@5": 0.0,
            "mrr@1": 0.0,
            "mrr@3": 0.0,
            "mrr@5": 0.0,
        }

    avg_chars = sum(int(r.get("context_chars", 0)) for r in records) / n
    non_empty = sum(1 for r in records if int(r.get("context_chars", 0)) > 0) / n

    def _mean_ir(key: str) -> float:
        return round(
            sum(float((r.get("ir_metrics") or {}).get(key, 0.0)) for r in records) / n, 4
        )

    return {
        "total_cases": n,
        "working_dir": str(working_dir),
        "mode": mode,
        "top_k": top_k,
        "chunk_top_k": chunk_top_k,
        "max_entity_tokens": max_entity_tokens,
        "max_relation_tokens": max_relation_tokens,
        "max_total_tokens": max_total_tokens,
        "embedding_model": embedding_model,
        "cache_path": cache_path,
        "avg_context_chars": round(avg_chars, 1),
        "non_empty_context_rate": round(non_empty, 4),
        "recall@1": _mean_ir("recall@1"),
        "recall@3": _mean_ir("recall@3"),
        "recall@5": _mean_ir("recall@5"),
        "mrr@1": _mean_ir("mrr@1"),
        "mrr@3": _mean_ir("mrr@3"),
        "mrr@5": _mean_ir("mrr@5"),
    }


async def _retrieve_contexts_async(
    test_cases: List[Dict[str, Any]],
    model,
    tokenizer,
    working_dir: str,
    mode: str,
    top_k: int,
    chunk_top_k: int,
    max_entity_tokens: int,
    max_relation_tokens: int,
    max_total_tokens: int,
    embedding_model: str,
    cache_path: Optional[str],
    device: str,
) -> Tuple[Dict[str, str], Dict[str, Any]]:
    import torch
    from lightrag import LightRAG, QueryParam
    from lightrag.utils import EmbeddingFunc
    from sentence_transformers import SentenceTransformer

    kb_path = Path(working_dir)
    if not (kb_path / "vdb_chunks.json").exists():
        raise FileNotFoundError(
            f"LightRAG working directory '{kb_path}' does not contain 'vdb_chunks.json'. "
            f"Ensure the knowledge base is indexed first."
        )

    cached_by_id = _load_cache(cache_path)
    uncached = [
        item for idx, item in enumerate(test_cases, 1)
        if str(item.get("pair_id", f"sample_{idx}")) not in cached_by_id
    ]

    if cache_path:
        os.makedirs(os.path.dirname(os.path.abspath(cache_path)), exist_ok=True)

    print(
        f"\n>>> LightRAG Context Retrieval | dir={kb_path} | mode={mode} | "
        f"top_k={top_k} chunk_top_k={chunk_top_k} max_total_tokens={max_total_tokens}"
    )
    print(f"    Total cases: {len(test_cases)} | Cached: {len(test_cases) - len(uncached)} | To retrieve: {len(uncached)}")

    if uncached:
        embed_device = device if device in ("cuda", "cpu", "mps") else ("cuda" if torch.cuda.is_available() else "cpu")
        print(f"    Loading embedding model '{embedding_model}' on {embed_device}...")
        embed_model = SentenceTransformer(embedding_model, device=embed_device)
        embed_lock = asyncio.Lock()

        async def local_embedding_func(texts: List[str]) -> np.ndarray:
            async with embed_lock:
                loop = asyncio.get_running_loop()
                embeddings = await loop.run_in_executor(
                    None, lambda: embed_model.encode(texts, normalize_embeddings=True)
                )
            return np.array(embeddings)

        llm_func = _make_hf_llm_func(model, tokenizer, max_new_tokens=512)
        rag = LightRAG(
            working_dir=str(kb_path),
            llm_model_func=llm_func,
            embedding_func=EmbeddingFunc(
                embedding_dim=384, max_token_size=512, func=local_embedding_func
            ),
            llm_model_max_async=1,
            enable_llm_cache=True,
        )
        await rag.initialize_storages()

        query_param = QueryParam(
            mode=mode,
            only_need_context=True,
            top_k=top_k,
            chunk_top_k=chunk_top_k,
            max_entity_tokens=max_entity_tokens,
            max_relation_tokens=max_relation_tokens,
            max_total_tokens=max_total_tokens,
            enable_rerank=False,
        )

        cache_fp = open(cache_path, "a", encoding="utf-8") if cache_path else None
        try:
            for i, item in enumerate(uncached, 1):
                pair_id = str(item.get("pair_id", f"uncached_{i}"))
                case_id = str(item.get("case_id", ""))
                target_disease = str(item.get("target_disease", ""))
                clinical_label = str(item.get("clinical_label", "POSITIVE"))
                query_text = str(item.get("clinical_presentation", "")).strip()

                raw_ctx = await rag.aquery(query_text, param=query_param)
                ctx_str = raw_ctx.strip() if isinstance(raw_ctx, str) else str(raw_ctx or "").strip()

                vdb_res = await rag.chunks_vdb.query(query_text, top_k=5)
                ir_metrics = compute_retrieval_ir_metrics(vdb_res, target_disease, case_id)

                rec = {
                    "pair_id": pair_id,
                    "case_id": case_id,
                    "target_disease": target_disease,
                    "clinical_label": clinical_label,
                    "retrieved_context": ctx_str,
                    "context_chars": len(ctx_str),
                    "ir_metrics": ir_metrics,
                    "retrieval_config": {
                        "working_dir": str(kb_path),
                        "mode": mode,
                        "top_k": top_k,
                        "chunk_top_k": chunk_top_k,
                        "max_entity_tokens": max_entity_tokens,
                        "max_relation_tokens": max_relation_tokens,
                        "max_total_tokens": max_total_tokens,
                    },
                }
                cached_by_id[pair_id] = rec
                if cache_fp is not None:
                    cache_fp.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    cache_fp.flush()

                if i == 1 or i % 25 == 0 or i == len(uncached):
                    print(
                        f"    [LightRAG Retrieve] {i:>3}/{len(uncached)} | "
                        f"pair_id={pair_id} | ctx_chars={len(ctx_str)} | "
                        f"R@5={ir_metrics.get('recall@5', 0.0):.0f}",
                        flush=True,
                    )
        finally:
            if cache_fp is not None:
                cache_fp.close()
            if hasattr(rag, "finalize_storages"):
                await rag.finalize_storages()
            del rag
            del embed_model
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()

    ordered_records: List[Dict[str, Any]] = []
    context_by_pair_id: Dict[str, str] = {}
    for idx, item in enumerate(test_cases, 1):
        pair_id = str(item.get("pair_id", f"sample_{idx}"))
        rec = cached_by_id.get(pair_id, {
            "pair_id": pair_id,
            "retrieved_context": "",
            "context_chars": 0,
            "ir_metrics": {},
        })
        ordered_records.append(rec)
        context_by_pair_id[pair_id] = str(rec.get("retrieved_context", ""))

    summary = _aggregate_retrieval_summary(
        records=ordered_records,
        working_dir=str(kb_path),
        mode=mode,
        top_k=top_k,
        chunk_top_k=chunk_top_k,
        max_entity_tokens=max_entity_tokens,
        max_relation_tokens=max_relation_tokens,
        max_total_tokens=max_total_tokens,
        embedding_model=embedding_model,
        cache_path=cache_path,
    )
    print(
        f"    Retrieval complete | avg_chars={summary['avg_context_chars']:.1f} | "
        f"R@1={summary['recall@1']:.4f} R@3={summary['recall@3']:.4f} R@5={summary['recall@5']:.4f} "
        f"MRR@5={summary['mrr@5']:.4f}"
    )
    return context_by_pair_id, summary


def retrieve_contexts_for_cases(
    test_cases: List[Dict[str, Any]],
    model,
    tokenizer,
    working_dir: str = DEFAULT_LIGHTRAG_WORKING_DIR,
    mode: str = "mix",
    top_k: int = 10,
    chunk_top_k: int = 5,
    max_entity_tokens: int = 600,
    max_relation_tokens: int = 600,
    max_total_tokens: int = 1500,
    embedding_model: str = DEFAULT_EMBEDDING_MODEL,
    cache_path: Optional[str] = None,
    device: str = "cuda",
) -> Tuple[Dict[str, str], Dict[str, Any]]:
    """Retrieve (and cache) LightRAG contexts once for all test cases."""
    return asyncio.run(
        _retrieve_contexts_async(
            test_cases=test_cases,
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
            cache_path=cache_path,
            device=device,
        )
    )


def build_simulated_rag_contexts(
    test_cases: List[Dict[str, Any]],
    working_dir: str = DEFAULT_LIGHTRAG_WORKING_DIR,
    mode: str = "mix",
    top_k: int = 10,
    chunk_top_k: int = 5,
    max_entity_tokens: int = 600,
    max_relation_tokens: int = 600,
    max_total_tokens: int = 1500,
    embedding_model: str = DEFAULT_EMBEDDING_MODEL,
    cache_path: Optional[str] = None,
) -> Tuple[Dict[str, str], Dict[str, Any]]:
    """Generate deterministic simulated contexts for --dry_run --use_lightrag."""
    records: List[Dict[str, Any]] = []
    context_by_pair_id: Dict[str, str] = {}
    for idx, item in enumerate(test_cases, 1):
        pair_id = str(item.get("pair_id", f"sample_{idx}"))
        disease = str(item.get("target_disease", "Infectious Disease"))
        ctx_str = (
            f"[Simulated Knowledge Graph Reference #{idx}]\n"
            f"Related reference cases discuss overlapping infectious etiologies including {disease}. "
            f"Confirm a diagnosis strictly from objective microbiological, serological, imaging, or "
            f"histopathological evidence in the current patient presentation."
        )
        ir_metrics = {
            "recall@1": 1.0 if idx % 2 == 1 else 0.0,
            "recall@3": 1.0 if idx % 3 != 0 else 0.0,
            "recall@5": 1.0,
            "mrr@1": 1.0 if idx % 2 == 1 else 0.0,
            "mrr@3": 1.0 if idx % 2 == 1 else (0.5 if idx % 3 != 0 else 0.0),
            "mrr@5": 1.0 if idx % 2 == 1 else (0.5 if idx % 3 != 0 else 0.2),
        }
        rec = {
            "pair_id": pair_id,
            "case_id": str(item.get("case_id", "")),
            "target_disease": disease,
            "clinical_label": str(item.get("clinical_label", "POSITIVE")),
            "retrieved_context": ctx_str,
            "context_chars": len(ctx_str),
            "ir_metrics": ir_metrics,
        }
        records.append(rec)
        context_by_pair_id[pair_id] = ctx_str

    if cache_path:
        os.makedirs(os.path.dirname(os.path.abspath(cache_path)), exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    summary = _aggregate_retrieval_summary(
        records=records,
        working_dir=str(working_dir),
        mode=mode,
        top_k=top_k,
        chunk_top_k=chunk_top_k,
        max_entity_tokens=max_entity_tokens,
        max_relation_tokens=max_relation_tokens,
        max_total_tokens=max_total_tokens,
        embedding_model=embedding_model,
        cache_path=cache_path,
    )
    return context_by_pair_id, summary
