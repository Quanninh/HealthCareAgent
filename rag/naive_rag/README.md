# NaiveRAG v3 — Clinical Decision Support Evaluation

Pipeline đánh giá 2 chặng (**Retrieval** + **Generation**) cho bài toán chẩn đoán 21 bệnh truyền nhiễm + `OUT_OF_SCOPE` trên bộ dữ liệu SOAP `data/v3` (0% patient leakage).

## Cấu trúc thư mục

- `NaiveRAG_v3.ipynb`: Notebook hoàn chỉnh để chạy trên Google Colab (GPU A100/T4/L4) hoặc Jupyter local.
- `naive_rag_v3.py`: Script Python tương đương để chạy trực tiếp qua CLI.
- `requirements.txt`: Danh sách thư viện Python cần thiết.

## Kiến trúc & Cấu hình

- **Knowledge Base**: `rag_knowledge_base.jsonl` (436 bản ghi SOAP gồm `POSITIVE` & `NEGATIVE`).
- **Unseen Test Set**: `test_benchmark.jsonl` (315 bản ghi gồm `POSITIVE` & `NEGATIVE` -> `OUT_OF_SCOPE`, 0% trùng `case_id` với KB).
- **Chunking & Vector DB**: `RecursiveCharacterTextSplitter(chunk_size=1200, chunk_overlap=200)` + ChromaDB (`cosine`) với `BAAI/bge-m3`.
- **Generator**: `llama3.2:3b` (Ollama, `temperature=0`).
- **Ragas Judge**: `qwen2.5:14b` (Ollama, `temperature=0`, `num_ctx=8192`) + `sentence-transformers/all-MiniLM-L6-v2`.

## Hướng dẫn chạy

### 1. Cài đặt môi trường & Ollama

```bash
pip install -r requirements.txt
ollama pull llama3.2:3b
ollama pull qwen2.5:14b
```

Khởi động Ollama server (khuyến nghị bật song song cho GPU 40GB):

```bash
OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NUM_PARALLEL=4 OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 ollama serve
```

### 2. Chạy bằng Script Python

```bash
python naive_rag_v3.py \
  --kb-file path/to/rag_knowledge_base.jsonl \
  --test-file path/to/test_benchmark.jsonl \
  --output-dir ./results \
  --max-workers 4
```

Tùy chọn hữu ích:
- `--max-cases 50`: chạy thử nhanh trên 50 ca.
- `--skip-ragas`: chỉ chạy IR Retrieval (`Recall@5`, `Top-1`, `MRR@5`) và `Diagnostic Accuracy`, bỏ qua bước chấm Ragas.

## Output

- `ragas_retrieval_metrics_v3_llama32_3b.csv`: Điểm `context_precision`, `context_recall`.
- `saved_rag_results_v3_llama32_3b.json`: Dự đoán chi tiết từng ca kèm `is_correct`.
- `ragas_generation_metrics_v3_llama32_3b.csv`: Điểm `faithfulness`, `answer_relevancy`, `answer_correctness`.
