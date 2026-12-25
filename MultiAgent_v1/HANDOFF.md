# MultiAgent_v1 — Context & Handoff

## 1. Goal
Build a clean, modular, SOLID multi-agent clinical diagnosis pipeline (`SLM-G ↔ Dual-Stream SLM-E`) based on `agentDiagram.xml` and `temp.md`, plus a later `v2` ablation adding targeted multi-round re-retrieval inspired by `MA-RAG` (`Papers/Multi-Round_Agentic_RAG/ma_rag_cr.tex`).

Task board (`tasks16Dec.md`, Anh Minh):
- Finalize RAG *(done: `NaiveRAG_v3.ipynb`, `NoRAG_v3.ipynb`)*
- Implement multi-agent (`MultiAgent_v1`)
- Measure quality vs. Base (`No-RAG`), `Naive RAG`, and ideally `Self-Consistency` (equal-compute baseline per `temp.md` §1).

## 2. Dataset (Temporary, do not wait for v4)
- Path: `/home/aminh/Projects/LocalAIProject/HealthCareAgent_SOAP/data/v3/`
  - `rag_knowledge_base.jsonl`: 436 SOAP records (394 patients; `POSITIVE=277`, `NEGATIVE=159`).
  - `test_benchmark.jsonl`: 315 records (283 patients; `POSITIVE=198`, `NEGATIVE=117`), **0% patient leakage** with KB.
- Schema note: v3 uses `target_disease`, `clinical_label`, `pair_id`, `case_id`, `soap_note` (no `diagnoses` or `patient_bucket`).
- Input rule: **strictly Subjective + Objective only** (`raw_case_text` and `assessment_and_plan` excluded from prompts).

## 3. Existing Baselines (Verified)
- `NaiveRAG_v3` vs `NoRAG_v3` (`POSITIVE`-only, N=198, `llama3.2:3b`, Judge `qwen2.5:14b`, after fixing `"Confirmed "` prefix + single pool-disease mapping):
  - IR Retrieval: `Recall@5=0.6465`, `Top-1=0.3232`, `MRR@5=0.443`
  - Ragas Retrieval: `Context Precision=0.1363`, `Context Recall=0.1844`
  - Ragas Generation (Naive RAG): `Faithfulness=0.2000`, `Answer Relevancy=0.6342`, `Answer Correctness=0.5042`
  - Diagnostic Accuracy: Naive RAG **`59.1% (117/198)`** vs No-RAG **`52.5% (104/198)`** (`+6.6%`)
- Deliverable folders ready to push: `/home/aminh/Projects/LocalAIProject/HealthCareAgent_NaiveRAG/{NaiveRAG,NoRAG}/`
- Reference notebooks: `MultiCaRe_Dataset/naive_rag_lab/{NaiveRAG_v3,NoRAG_v3,NaiveRAG_v3_positive_test}.ipynb`

## 4. Team Sync Decisions
- **SLM-G model**: `meta-llama/Llama-3.2-3B-Instruct` + Khoi's LoRA adapter from branch `origin/finetune` (`checkpoints_llama32_3b/final_adapter`, epoch 2.0, `r=16`, `lora_alpha=32`, NOT `checkpoint-110`/`220`).
  - Load via `AutoModelForCausalLM.from_pretrained(...)` + `PeftModel.from_pretrained(...)`.
  - **Keep Khoi's native 3-part format & clean-prose S+O input** (no retraining): `Clinical Label` / `Target Disease` / `Assessment & Confirmation`.
  - Khoi's `origin/finetune` eval on full 315 test: 3B FT Balanced Acc **77.91%**, Macro-F1 **77.72%**; 8B FT also exists (Balanced Acc **86.91%**, Macro-F1 **87.04%**).
- **SLM-E model**: TBD (independent session; preferably different model family, e.g. `qwen2.5:14b` or `qwen2.5:7b` on Colab A100 40GB).
- **Khoa & Khai**: still cleaning/auditing new data (`02_paper_recommendations.md`). **Quan**: DPO with `gpt-4o-mini` (multi-agent traces could later be reused as preference pairs).

## 5. What Is Already Built (`HealthCareAgent_NaiveRAG/MultiAgent_v1/`)
All blocks up through **SLM-G** (verified with `py_compile` and `tests/test_blocks_local.py` using mocks, no GPU needed):
- `config.py`: `PipelineConfig`, `DISEASE_POOL` (21 diseases), `norm_disease`, `canonical_disease`, `normalize_predicted_to_pool`, `check_prediction_correct`.
- `schemas.py`: `CaseInput`, `RetrievedChunk`, `Claim`, `GeneratorOutput`, `EvaluatorOutput` (contract reserved for SLM-E), `GenerationResult`.
- `interfaces.py`: ABCs (`Preprocessor`, `Retriever`, `Generator`, `Evaluator`).
- `preprocessor.py`: `SoapPreprocessor` (matches Khoi's `format_soap_presentation`, clean prose without `[SUBJECTIVE]`/`[OBJECTIVE]` headers) + `load_test_cases`.
- `retriever.py`: `ChromaRetriever` (deterministic `BAAI/bge-m3`, chunking `1200/200`). Note: Pre-processed S+O feeds Retriever (fixes `agentDiagram.xml` arrow from raw text).
- `parser.py`: `ThreePartOutputParser` converting Khoi's 3-part output into `GeneratorOutput` (`clinical_label`, `candidate`, `trace` with `C1, C2...` claim IDs, `differential`, `raw_assessment`, `raw_output`).
- `generator.py`: `LlamaLoRAGenerator` (`PeftModel`, verbatim Khoi prompt, optional RAG chunks + `feedback` block for revision, default `include_candidate_hint=False`).
- `pipeline.py`: `GenerationPipeline` + `save_results_jsonl`.
- `tests/test_blocks_local.py`: passing local mock unit test.

## 6. Key Design Gaps & Next Steps
1. **Pick `SLM-E` model** (independent session, different family preferred).
2. **Build `evaluator.py`**: Dual-Stream Evaluator implementing `Evaluator`:
   - Stream 1 (Factuality): claim-level support (`supported / contradicted / unsupported / unknown`), backward verification (`candidate -> expected findings -> present in case?`), reasoning-to-output consistency.
   - Stream 2 (Clinical Logic): inter-disease constraints, contraindications, safety/risk flag, differential completeness.
   - Structured JSON output (`EvaluatorOutput`) with localized claim IDs + `required_evidence`.
3. **Build `controller.py` & Revision loop**: max 2–3 iterations, stop on `PASS` or no score progress, confidence gate, evidence-based rebuttal (avoid false-negative undermining), fallback to differential + uncertainty.
4. **Build Colab runner notebook** (`run_v1.ipynb`) + `requirements.txt` + `README.md`.
5. **v2 Upgrade (`MA-RAG` idea)**: Close the missing arrow in `agentDiagram.xml` by feeding `required_evidence` / `candidate` vs `differential` conflict back into `Retriever` for targeted round-2/3 retrieval.
6. **Evaluation metrics**: Accuracy (`All`/`POSITIVE`/`NEGATIVE`), Reasoning-to-Output consistency, **Evaluator false-acceptance rate** (per `CLExEval` in `temp.md`), and compare against `No-RAG`, `Naive RAG`, and `Self-Consistency`.

## 7. Key Reference Files
- `/home/aminh/Projects/LocalAIProject/agentDiagram.xml`
- `/home/aminh/Projects/LocalAIProject/temp.md`
- `/home/aminh/Projects/LocalAIProject/tasks16Dec.md`
- `/home/aminh/Projects/LocalAIProject/Papers/5_agent_orchestration_patterns_backed_by_research.md`
- `/home/aminh/Projects/LocalAIProject/Papers/Multi-Round_Agentic_RAG/ma_rag_cr.tex`
