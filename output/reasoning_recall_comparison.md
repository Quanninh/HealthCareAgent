# Reasoning Recall Comparison Report

- **Generated At:** 2027-01-02 06:58:20 UTC
- **Mode:** `judge`
- **Judge Model:** `Qwen/Qwen2.5-14B-Instruct`
- **Cache Path:** `/home/koikk/HealthCareAgent/eval_results/reasoning_recall_cache.jsonl`

| Run | Cases | Reasoning Recall | Strict Recall | Diagnosis | Evidence | Differential | Management | Avg Gold Steps | Backend |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| `comparison_cases (base)` | 315 | **0.6009** | 0.5052 | 0.6546 | 0.5661 | 0.7470 | 0.5107 | 6.63 | `judge:Qwen/Qwen2.5-14B-Instruct` |
| `comparison_cases (ft)` | 315 | **0.6448** | 0.5404 | 0.7159 | 0.6289 | 0.6487 | 0.6256 | 6.63 | `judge:Qwen/Qwen2.5-14B-Instruct` |
| `dpo_8b_sft/eval_records_finetuned` | 315 | **0.6496** | 0.5470 | 0.7411 | 0.6328 | 0.6620 | 0.6187 | 6.63 | `judge:Qwen/Qwen2.5-14B-Instruct` |
| `dpo_onpolicy_8b_sft/eval_records_finetuned` | 315 | **0.7293** | 0.6322 | 0.7645 | 0.7057 | 0.7810 | 0.6980 | 6.63 | `judge:Qwen/Qwen2.5-14B-Instruct` |
| `dpo_onpolicy_v2_8b_sft/eval_records_finetuned` | 315 | **0.6551** | 0.5517 | 0.7195 | 0.6436 | 0.6640 | 0.6363 | 6.63 | `judge:Qwen/Qwen2.5-14B-Instruct` |
| `dpo_onpolicy_v3_8b_sft/eval_records_finetuned` | 315 | **0.6545** | 0.5514 | 0.7202 | 0.6382 | 0.6767 | 0.6337 | 6.63 | `judge:Qwen/Qwen2.5-14B-Instruct` |
| `lightrag_hybrid/comparison_cases (base)` | 315 | **0.5449** | 0.4537 | 0.5883 | 0.5285 | 0.6664 | 0.4891 | 6.63 | `judge:Qwen/Qwen2.5-14B-Instruct` |
| `lightrag_hybrid/comparison_cases (ft)` | 315 | **0.5677** | 0.4693 | 0.6409 | 0.5540 | 0.6056 | 0.5415 | 6.63 | `judge:Qwen/Qwen2.5-14B-Instruct` |
| `raft_distractor_only/eval_records_finetuned` | 315 | **0.6353** | 0.5329 | 0.7013 | 0.6365 | 0.6488 | 0.6163 | 6.63 | `judge:Qwen/Qwen2.5-14B-Instruct` |
| `raft_lightrag/eval_records_finetuned` | 315 | **0.6346** | 0.5281 | 0.7052 | 0.6340 | 0.6472 | 0.6270 | 6.63 | `judge:Qwen/Qwen2.5-14B-Instruct` |
| `raft_no_rag/eval_records_finetuned` | 315 | **0.6235** | 0.5238 | 0.7030 | 0.6227 | 0.6241 | 0.6087 | 6.63 | `judge:Qwen/Qwen2.5-14B-Instruct` |
