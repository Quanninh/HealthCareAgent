"""HuggingFace CausalLM generator using the team's 3-part clinical format."""

from typing import List, Optional

from interfaces import Generator, RetrievedChunk, TestCase


DEFAULT_SYSTEM_PROMPT = (
    "You are an expert infectious disease clinician and diagnostic adjudicator. "
    "Evaluate the patient's clinical presentation (history, physical examination, "
    "and diagnostic workup) to determine whether the target disease is confirmed "
    "(POSITIVE) or ruled out (NEGATIVE), establish the definitive diagnosis, cite "
    "confirmatory microbiological or clinical evidence, explain differential diagnoses "
    "ruled out, and summarize the management plan and clinical outcome.\n"
    "Respond strictly using this 3-part format:\n"
    "Clinical Label: <POSITIVE or NEGATIVE>\n"
    "Target Disease: <Confirmed or ruled-out disease>\n"
    "Assessment & Confirmation: <Definitive diagnosis, confirmatory evidence, differential diagnoses ruled out, and management/outcome>"
)

DEFAULT_QUESTION_OPEN = "Which diseases is the patient positive?"


def build_clinical_user_prompt(
    clinical_findings: str,
    retrieved_chunks: Optional[List[RetrievedChunk]] = None,
    target_disease: Optional[str] = None,
    include_candidate_hint: bool = False,
) -> str:
    """Build the 3-part clinical user prompt aligned with `core/evaluation` and MultiAgent_v1."""
    use_hint = bool(include_candidate_hint and target_disease)
    if use_hint:
        question_text = f"Is the patient POSITIVE or NEGATIVE for {target_disease}?"
        hint_line = f"Candidate Target Disease: {target_disease}\n\n"
    else:
        question_text = DEFAULT_QUESTION_OPEN
        hint_line = ""

    rag_block = ""
    if retrieved_chunks:
        formatted = [
            chunk.format_for_prompt(rank=idx)
            for idx, chunk in enumerate(retrieved_chunks, start=1)
        ]
        rag_block = (
            "Reference Clinical Cases (from Knowledge Base):\n"
            + "\n\n".join(formatted)
            + "\n\n"
        )

    return (
        f"Instruction: Evaluate the clinical presentation below and answer the question: {question_text}\n"
        f"Provide your response in the exact 3-part format:\n"
        f"Clinical Label: POSITIVE or NEGATIVE\n"
        f"Target Disease: <Confirmed or Evaluated Disease>\n"
        f"Assessment & Confirmation: Definitive diagnosis, confirmatory evidence, differential diagnoses ruled out, and management/outcome.\n\n"
        f"{hint_line}"
        f"{rag_block}"
        f"Clinical Presentation:\n{clinical_findings}\n\n"
        f"Question: {question_text}"
    )


class HuggingFaceGenerator(Generator):
    """Loads any HF CausalLM (default Llama-3.1-8B-Instruct) with optional 4-bit & LoRA."""

    def __init__(
        self,
        model_name: str = "meta-llama/Llama-3.1-8B-Instruct",
        adapter_path: Optional[str] = None,
        include_candidate_hint: bool = False,
        max_new_tokens: int = 512,
        temperature: float = 0.0,
        top_p: float = 0.9,
        load_in_4bit: bool = True,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
    ):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.model_name = model_name
        self.include_candidate_hint = include_candidate_hint
        self.max_new_tokens = max_new_tokens
        self.temperature = temperature
        self.top_p = top_p
        self.system_prompt = system_prompt

        self.tokenizer = AutoTokenizer.from_pretrained(model_name)
        if self.tokenizer.pad_token is None:
            self.tokenizer.pad_token = self.tokenizer.eos_token

        if load_in_4bit and torch.cuda.is_available():
            from transformers import BitsAndBytesConfig

            model_kwargs = {
                "device_map": {"": 0},
                "quantization_config": BitsAndBytesConfig(
                    load_in_4bit=True,
                    bnb_4bit_compute_dtype=torch.bfloat16,
                    bnb_4bit_quant_type="nf4",
                ),
            }
        else:
            model_kwargs = {
                "device_map": "auto",
                "torch_dtype": torch.bfloat16 if torch.cuda.is_available() else torch.float32,
            }

        base_model = AutoModelForCausalLM.from_pretrained(model_name, **model_kwargs)
        if adapter_path:
            from peft import PeftModel

            self.model = PeftModel.from_pretrained(base_model, adapter_path)
        else:
            self.model = base_model
        self.model.eval()

    def generate(
        self,
        case: TestCase,
        retrieved_chunks: List[RetrievedChunk],
    ) -> tuple[str, str]:
        import torch

        user_prompt = build_clinical_user_prompt(
            clinical_findings=case.clinical_presentation,
            retrieved_chunks=retrieved_chunks,
            target_disease=case.target_disease,
            include_candidate_hint=self.include_candidate_hint,
        )
        messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        prompt_text = self.tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        inputs = self.tokenizer(prompt_text, return_tensors="pt").to(self.model.device)
        prompt_len = inputs["input_ids"].shape[1]

        gen_kwargs = {
            "max_new_tokens": self.max_new_tokens,
            "do_sample": self.temperature > 0.0,
            "pad_token_id": self.tokenizer.pad_token_id,
        }
        if self.temperature > 0.0:
            gen_kwargs["temperature"] = self.temperature
            gen_kwargs["top_p"] = self.top_p

        with torch.no_grad():
            output_ids = self.model.generate(**inputs, **gen_kwargs)

        new_tokens = output_ids[0][prompt_len:]
        generated_text = self.tokenizer.decode(
            new_tokens,
            skip_special_tokens=True,
            clean_up_tokenization_spaces=False,
        ).strip()
        return user_prompt, generated_text
