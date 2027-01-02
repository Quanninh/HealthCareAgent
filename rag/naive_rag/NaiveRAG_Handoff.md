# Handoff: Chạy Baseline `2. NaiveRAG` (`Llama-3.1-8B-Instruct` + Pre-computed ChromaDB)

Tài liệu hướng dẫn Khải chạy **Version 2 (`NaiveRAG`)** trên bộ dữ liệu cũ (`test_benchmark.jsonl`, đủ **315 ca** gồm cả `POSITIVE` lẫn `NEGATIVE`) bằng module **`NaiveRAG/` độc lập (đã refactor theo SOLID)** trên branch **`naive_no-rag-v3`**, đảm bảo so sánh công bằng 100% với `1. NoRAG` và `3. MultiAgent_v1` qua bộ chấm chung `core/evaluation`.

---

## 1. Cấu hình chuẩn thống nhất với cả team

- **Base Model:** `meta-llama/Llama-3.1-8B-Instruct` (Hugging Face, **không gắn LoRA adapter**, lượng tử hóa **4-bit NF4** mặc định để khớp với `1. NoRAG` và `3. MultiAgent_v1`, chỉ tốn ~5.5 GB VRAM).
- **Retriever:** Pre-computed persistent **`chroma_db/`** (`BAAI/bge-m3`, `chunk_size=1200`, `overlap=200`, `top_k=5`, 994 chunks / 394 bệnh nhân) — **không cần embed lại KB lúc chạy**.
- **Dataset:** `test_benchmark.jsonl` (`dataset/dataset_ver1/test_benchmark.jsonl` trên `main` — 315 ca: 198 `POSITIVE`, 117 `NEGATIVE`, 0% patient leakage).
- **Prompt & Format:** Dùng **3-part clinical format** chuẩn (`Clinical Label` / `Target Disease` / `Assessment & Confirmation`) và tiền xử lý S+O văn xuôi sạch khớp 100% với `core/dataset.py` & `core/evaluation`.
- **Thời gian chạy dự kiến:** ~25–35 phút cho đủ 315 ca trên GPU T4 / L4 / RTX 12GB+ (vì chỉ chạy 1 model 8B, không có `SLM-E` hay vòng lặp).

---

## 2. Những file cần có để chạy

Kéo code mới nhất từ branch **`naive_no-rag-v3`** (thư mục `NaiveRAG/`):
1. **Code `NaiveRAG/`:**
   - `config.py`
   - `interfaces.py`
   - `preprocessor.py`
   - `retriever.py`
   - `generator.py`
   - `naive_rag_v3.py`
   - `requirements.txt`
2. **Pre-computed Vector DB:** thư mục **`chroma_db/`** (~17 MB, đặt ngay bên trong `NaiveRAG/chroma_db/` — không cần embed lại `rag_knowledge_base.jsonl`).
3. **Test set:** **`test_benchmark.jsonl`** (lấy tại `dataset/dataset_ver1/test_benchmark.jsonl` trên branch `main`).
   *(Chỉ cần `rag_knowledge_base.jsonl` nếu muốn build lại `chroma_db/` từ đầu.)*

---

## 3. Cài đặt & Đăng nhập Hugging Face

```bash
cd NaiveRAG
pip install -r requirements.txt
```

Đăng nhập tài khoản Hugging Face đã được Meta duyệt quyền tải **`meta-llama/Llama-3.1-8B-Instruct`**:
```bash
huggingface-cli login
# hoặc export HF_TOKEN=hf_...
```

---

## 4. Lệnh chạy `2. NaiveRAG` trên đủ 315 ca

```bash
python naive_rag_v3.py \
  --model meta-llama/Llama-3.1-8B-Instruct \
  --test-file /path/to/test_benchmark.jsonl \
  --persist-dir chroma_db \
  --embed-device cpu \
  --top-k 5 \
  --4bit \
  --output-dir results_naiverag_8b_full
```

*(Lưu ý: script tự động lưu từng ca ngay khi chạy xong vào `naive_rag_results.jsonl`. Nếu chạy trên A100 muốn chạy `bfloat16` thì đổi `--4bit` thành `--no-4bit`, nhưng khuyến nghị giữ `--4bit` để đồng nhất với `1. NoRAG` và `3. MultiAgent_v1`.)*

### Kiểm tra log khi bắt đầu chạy
Phải thấy 2 dòng này (đảm bảo đủ 315 ca và không embed lại KB):
```text
[OK] Loaded 315 test cases from '.../test_benchmark.jsonl' (cases 1..315 of 315).
[OK] ChromaDB ready at 'chroma_db' (chunks=994, unique_docs=394, rebuilt=False).
```

---

## 5. File kết quả cần gửi lại sau khi chạy xong

Gửi lại thư mục `results_naiverag_8b_full/` gồm 2 file:
1. **`naive_rag_results.jsonl`** — 315 dòng JSONL chứa `pair_id`, `case_id`, `target_disease`, `clinical_label`, `generated_text` (chuẩn 3-part), và `retrieved_contexts`.
2. **`run_metadata.json`** — thông số chạy + điểm IR retrieval (`Recall@5`, `Top-1`, `MRR@5`).

### (Tùy chọn) Tự chấm bằng bộ `core/evaluation` của team
```bash
python evaluation/evaluate_predictions.py \
  --dataset /path/to/test_benchmark.jsonl \
  --pred-files NaiveRAG/results_naiverag_8b_full/naive_rag_results.jsonl \
  --model-name "NaiveRAG_Llama3.1_8B_Base" \
  --output-dir eval_out_naiverag_8b
```
Output sinh ra `eval_summary.json`, `eval_records.jsonl`, và `eval_report.md` (đủ cả 6 track metrics chuẩn của team).
