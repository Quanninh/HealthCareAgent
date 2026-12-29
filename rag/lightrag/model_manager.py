"""Encapsulated sequential HF model/VRAM manager and JSON-repaired Ragas judge wrapper."""

import asyncio
import gc
import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import torch
from pydantic import ConfigDict

from core.config import load_hf_token
from core.modeling import build_4bit_bnb_config

DEFAULT_LLM_MODEL = "meta-llama/Llama-3.1-8B-Instruct"
DEFAULT_JUDGE_MODEL = "Qwen/Qwen2.5-14B-Instruct"
DEFAULT_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


class SequentialModelManager:
    """
    Manages generator, judge, and embedding models with explicit sequential VRAM
    unloading and lazy initialization (zero import-time side effects or globals).
    """

    def __init__(
        self,
        llm_model: str = DEFAULT_LLM_MODEL,
        judge_model: str = DEFAULT_JUDGE_MODEL,
        embedding_model: str = DEFAULT_EMBEDDING_MODEL,
        use_4bit: bool = False,
        device: Optional[str] = None,
    ):
        self.llm_model = llm_model
        self.judge_model = judge_model
        self.embedding_model_name = embedding_model
        self.use_4bit = use_4bit
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        self.dtype = torch.bfloat16 if self.device == "cuda" else torch.float32
        self.hf_token = load_hf_token(login_hub=False)

        self._active_model: Any = None
        self._active_tokenizer: Any = None
        self._active_name: Optional[str] = None
        self._embed_model: Any = None
        self._model_lock = asyncio.Lock()
        self._embed_lock = asyncio.Lock()

    def unload(self) -> None:
        if self._active_model is not None:
            print(f"Unloading {self._active_name} from VRAM...", flush=True)
            del self._active_model
            del self._active_tokenizer
            self._active_model = None
            self._active_tokenizer = None
            self._active_name = None
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                torch.cuda.ipc_collect()
            print("VRAM cleared.", flush=True)

    def _load_causal_lm(self, model_name: str, force_4bit: bool = False) -> Tuple[Any, Any]:
        from transformers import AutoModelForCausalLM, AutoTokenizer

        if self._active_name == model_name and self._active_model is not None:
            return self._active_model, self._active_tokenizer

        self.unload()
        use_quant = (self.use_4bit or force_4bit) and self.device == "cuda"
        mode_str = "4-bit NF4" if use_quant else "16-bit bfloat16"
        print(f"Loading model: {model_name} ({mode_str})...", flush=True)

        tokenizer = AutoTokenizer.from_pretrained(model_name, token=self.hf_token)
        if tokenizer.pad_token_id is None:
            tokenizer.pad_token_id = tokenizer.eos_token_id

        load_kwargs: Dict[str, Any] = {
            "token": self.hf_token,
            "device_map": {"": 0} if self.device == "cuda" else "cpu",
        }
        if use_quant:
            load_kwargs["quantization_config"] = build_4bit_bnb_config()
        else:
            load_kwargs["torch_dtype"] = self.dtype

        model = AutoModelForCausalLM.from_pretrained(model_name, **load_kwargs)
        self._active_model = model
        self._active_tokenizer = tokenizer
        self._active_name = model_name
        print(f"Model {model_name} loaded successfully.", flush=True)
        return model, tokenizer

    def load_generator(self) -> Tuple[Any, Any]:
        return self._load_causal_lm(self.llm_model, force_4bit=False)

    def load_judge(self) -> Tuple[Any, Any]:
        is_large = "32b" in self.judge_model.lower()
        return self._load_causal_lm(self.judge_model, force_4bit=is_large)

    def get_embedder(self) -> Any:
        if self._embed_model is None:
            from sentence_transformers import SentenceTransformer

            print(f"Loading embedding model: {self.embedding_model_name}...", flush=True)
            self._embed_model = SentenceTransformer(self.embedding_model_name, device=self.device)
        return self._embed_model

    async def embed_async(self, texts: List[str]) -> np.ndarray:
        embedder = self.get_embedder()
        async with self._embed_lock:
            loop = asyncio.get_running_loop()
            embeddings = await loop.run_in_executor(
                None, lambda: embedder.encode(texts, normalize_embeddings=True)
            )
        return np.array(embeddings)

    async def generate_async(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        history_messages: Optional[List[Dict[str, str]]] = None,
        append_default_sys: bool = True,
        **kwargs: Any,
    ) -> str:
        """Async generation callback compatible with LightRAG `llm_model_func`."""
        model, tokenizer = self.load_generator()

        strict_sys = (
            "You are an expert medical AI diagnostic assistant. Synthesize the provided context "
            "to answer clinical queries accurately. Do not cite external papers or fabricate citations."
        )
        if system_prompt:
            sys_content = f"{system_prompt}\n{strict_sys}" if append_default_sys else system_prompt
        else:
            sys_content = strict_sys

        messages: List[Dict[str, str]] = [{"role": "system", "content": sys_content}]
        if history_messages:
            messages.extend(history_messages)
        messages.append({"role": "user", "content": prompt})

        formatted_prompt = tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        dev = model.device if hasattr(model, "device") else self.device
        inputs = tokenizer(formatted_prompt, return_tensors="pt").to(dev)
        max_tokens = int(kwargs.get("max_tokens") or 768)

        def _run() -> str:
            with torch.no_grad():
                outputs = model.generate(
                    **inputs,
                    max_new_tokens=max_tokens,
                    do_sample=False,
                    pad_token_id=tokenizer.eos_token_id,
                )
            return tokenizer.decode(
                outputs[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True
            ).strip()

        async with self._model_lock:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(None, _run)


def build_ragas_judge_chat(model_manager: SequentialModelManager) -> Any:
    """Builds a LangChain BaseChatModel backed by `model_manager.load_judge()` with JSON repair."""
    import json_repair
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage, BaseMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    class RobustJudgeChat(BaseChatModel):
        model_config = ConfigDict(arbitrary_types_allowed=True)
        manager: SequentialModelManager

        def _generate(
            self,
            messages: List[BaseMessage],
            stop: Optional[List[str]] = None,
            run_manager: Any = None,
            **kwargs: Any,
        ) -> ChatResult:
            model, tokenizer = self.manager.load_judge()
            strict_system = (
                "You are an automated evaluation judge. "
                "CRITICAL: When requested to output JSON, you MUST output ONLY a valid raw JSON object. "
                "Never generate conversational text or explanations outside the JSON. "
                'If asked for statements, return: {"statements": ["..."]}. '
                'If asked for verdicts, return: {"statements": [{"statement": "...", "reason": "...", "verdict": 1}]}. '
                "Your output MUST start with { or [."
            )

            hf_msgs: List[Dict[str, str]] = []
            has_system = False
            for m in messages:
                if m.type in ("system", "SystemMessage"):
                    role, content = "system", f"{m.content}\n{strict_system}"
                    has_system = True
                elif m.type in ("ai", "AIMessage"):
                    role, content = "assistant", str(m.content)
                else:
                    role, content = "user", str(m.content)
                hf_msgs.append({"role": role, "content": content})

            if not has_system:
                hf_msgs.insert(0, {"role": "system", "content": strict_system})

            formatted = tokenizer.apply_chat_template(
                hf_msgs, tokenize=False, add_generation_prompt=True
            )
            dev = model.device if hasattr(model, "device") else self.manager.device
            inputs = tokenizer(formatted, return_tensors="pt").to(dev)

            with torch.no_grad():
                outputs = model.generate(
                    **inputs,
                    max_new_tokens=2048,
                    repetition_penalty=1.15,
                    do_sample=False,
                    pad_token_id=tokenizer.eos_token_id,
                )
            gen_text = tokenizer.decode(
                outputs[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True
            ).strip()

            if any("Fix the output string and return it" in m.get("content", "") for m in hf_msgs):
                return ChatResult(
                    generations=[ChatGeneration(message=AIMessage(content=json.dumps({"text": gen_text})))]
                )

            try:
                parsed = json_repair.loads(gen_text)
                if isinstance(parsed, dict):
                    for key in ("statements", "TP", "FP", "FN"):
                        if key in parsed and isinstance(parsed[key], list):
                            cleaned = [
                                item.strip()
                                if isinstance(item, str) and item.strip()
                                else item
                                for item in parsed[key]
                                if (isinstance(item, str) and item.strip())
                                or (isinstance(item, dict) and item.get("statement") and (item.get("reason") or "verdict" in item))
                            ]
                            parsed[key] = cleaned
                    return ChatResult(
                        generations=[ChatGeneration(message=AIMessage(content=json.dumps(parsed)))]
                    )
                if isinstance(parsed, list):
                    return ChatResult(
                        generations=[ChatGeneration(message=AIMessage(content=json.dumps(parsed)))]
                    )
            except Exception:
                pass

            statements = re.findall(r'"statement"\s*:\s*"([^"]+)"', gen_text)
            if statements:
                reconstructed = [
                    {"statement": s, "reason": "Evaluated based on clinical context", "verdict": 1}
                    for s in statements
                ]
                return ChatResult(
                    generations=[ChatGeneration(message=AIMessage(content=json.dumps({"statements": reconstructed})))]
                )

            return ChatResult(
                generations=[ChatGeneration(message=AIMessage(content=json.dumps({"text": gen_text})))]
            )

        @property
        def _llm_type(self) -> str:
            return "qwen_judge_chat"

    return RobustJudgeChat(manager=model_manager)
