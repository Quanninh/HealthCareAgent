"""One-time script to embed and persist rag_knowledge_base.jsonl into ChromaDB.

Run this once whenever the KB changes:
    python build_kb_index.py --kb rag_knowledge_base.jsonl --persist-dir chroma_db

Afterwards, `run_pipeline.py` opens the persisted `chroma_db/` directory directly
without re-embedding the knowledge base on every run.
"""

import argparse
import os
import sys

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if THIS_DIR not in sys.path:
    sys.path.insert(0, THIS_DIR)

from config import PipelineConfig
from retriever import ChromaRetriever


def parse_args() -> argparse.Namespace:
    cfg = PipelineConfig()
    parser = argparse.ArgumentParser(
        description="Pre-compute and persist ChromaDB embeddings for MultiAgent_v1 KB."
    )
    parser.add_argument("--kb", default=cfg.kb_path, help="Path to rag_knowledge_base.jsonl")
    parser.add_argument(
        "--persist-dir",
        default=cfg.persist_dir or "chroma_db",
        help="Directory where ChromaDB files will be saved",
    )
    parser.add_argument("--collection", default=cfg.collection_name, help="ChromaDB collection name")
    parser.add_argument("--embed-model", default=cfg.embed_model_name, help="Embedding model name")
    parser.add_argument("--chunk-size", type=int, default=cfg.chunk_size)
    parser.add_argument("--chunk-overlap", type=int, default=cfg.chunk_overlap)
    parser.add_argument("--device", default=cfg.embed_device, help="Embedding device (cpu or cuda)")
    parser.add_argument(
        "--force-rebuild",
        action="store_true",
        help="Rebuild embeddings even if persist_dir already contains a collection",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not os.path.exists(args.kb):
        raise FileNotFoundError(f"KB file not found: {args.kb}")

    print(f"Loading embedder '{args.embed_model}' on device='{args.device}'...")
    retriever = ChromaRetriever(
        embed_model_name=args.embed_model,
        chunk_size=args.chunk_size,
        chunk_overlap=args.chunk_overlap,
        collection_name=args.collection,
        device=args.device,
        persist_dir=args.persist_dir,
    )

    count = retriever.ensure_indexed(args.kb, force_rebuild=args.force_rebuild)
    print(
        f"[OK] Persisted KB ready at '{args.persist_dir}' "
        f"(collection='{args.collection}', chunks={count}, unique_docs={len(retriever.kb_case_ids)})."
    )


if __name__ == "__main__":
    main()
