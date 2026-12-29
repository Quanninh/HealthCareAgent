# NoRAG v3 — Zero-Shot Baseline Evaluation

Baseline **Zero-Shot No-RAG** (không dùng ChromaDB / retrieval) để đối chiếu trực tiếp với `NaiveRAG_v3` trên cùng bộ dữ liệu `data/v3/test_benchmark.jsonl`, cùng Generator (**Llama 3.2 3B**) và cùng Judge (**Qwen 2.5 14B**).

## Cấu trúc thư mục

- `NoRAG_v3.ipynb`: Notebook hoàn chỉnh để chạy trên Google Colab hoặc Jupyter local.
- `no_rag_v3.py`: Script Python tương đương để chạy trực tiếp qua CLI.
- `requirements.txt`: Danh sách thư viện Python cần thiết.

## Hướng dẫn chạy

### 1. Cài đặt môi trường & Ollama

```bash
pip install -r requirements.txt
ollama pull llama3.2:3b
ollama pull qwen2.5:14b
```

Khởi động Ollama server:

```bash
OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NUM_PARALLEL=4 OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 ollama serve
```

### 2. Chạy bằng Script Python

Chạy toàn bộ `test_benchmark.jsonl` (315 ca):

```bash
python no_rag_v3.py \
  --test-file path/to/test_benchmark.jsonl \
  --output-dir ./results \
  --max-workers 4
```

Chỉ chạy tập con `clinical_label == "POSITIVE"` (198 ca):

```bash
python no_rag_v3.py \
  --test-file path/to/test_benchmark.jsonl \
  --only-positive \
  --output-dir ./results \
  --max-workers 4
```

## Output

- `saved_no_rag_results_v3_llama32_3b.json` (hoặc `_v3_positive_`): Dự đoán chi tiết từng ca kèm `is_correct`.
- `ragas_no_rag_generation_metrics_v3_llama32_3b.csv` (hoặc `_v3_positive_`): Điểm `answer_relevancy`, `answer_correctness`.
- Nếu thư mục `--output-dir` có sẵn file kết quả của `NaiveRAG_v3`, script sẽ tự động in thêm bảng so sánh đối đầu (`Delta`).
