"""2x2 clinical diagnosis orchestrator and modular 3-step Multi-Agent pipeline.

Modes supported:
- `direct`          : use_rag=False, use_multi_agent=False
- `rag`             : use_rag=True,  use_multi_agent=False
- `multi_agent`     : use_rag=False, use_multi_agent=True
- `rag_multi_agent` : use_rag=True,  use_multi_agent=True

To swap in a custom multi-agent architecture (e.g., LangGraph / CrewAI / clinical
consensus graph) later, replace `MultiAgentPipeline.run(...)` while keeping the
same return contract `(final_response: str, trace: list[AgentTraceStep])`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

from llm_provider import LLMProvider, ProviderType
from rag_service import RAGRetriever
from schemas import (
    DEFAULT_SYSTEM_PROMPT,
    AgentTraceStep,
    Message,
    ModeType,
    RetrievedCase,
)


@dataclass
class OrchestrationResult:
    content: str
    mode_used: ModeType
    model_used: str
    provider_used: ProviderType
    total_latency_ms: int
    rag_is_placeholder: Optional[bool]
    retrieved_cases: list[RetrievedCase] = field(default_factory=list)
    agent_trace: list[AgentTraceStep] = field(default_factory=list)


def format_retrieved_cases(cases: list[RetrievedCase]) -> str:
    """Format retrieved clinical reference cases into a compact prompt block."""
    if not cases:
        return ""

    lines = [
        "Retrieved Clinical Reference Cases (use as supporting context; verify relevance):"
    ]
    for idx, case in enumerate(cases, start=1):
        tag = " [PLACEHOLDER KB]" if case.is_placeholder else ""
        lines.append(
            f"{idx}. {case.case_id}{tag} | {case.title} | Diagnosis: {case.diagnosis} "
            f"(relevance: {case.score:.2f})\n   Summary: {case.snippet}"
        )
    return "\n".join(lines)


def _format_recent_history(history: list[Message], max_messages: int = 6) -> list[dict[str, str]]:
    """Convert recent session messages to chat role/content dicts."""
    recent = history[-max_messages:] if history else []
    return [{"role": msg.role, "content": msg.content} for msg in recent]


class MultiAgentPipeline:
    """Encapsulated 3-step clinical reasoning pipeline: Intake -> Diagnostician -> Verifier."""

    async def run(
        self,
        provider: LLMProvider,
        model: str,
        temperature: float,
        user_prompt: str,
        history: list[Message],
        retrieved_cases: list[RetrievedCase],
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
    ) -> tuple[str, list[AgentTraceStep]]:
        trace: list[AgentTraceStep] = []
        history_summary = self._summarize_history(history)
        rag_block = format_retrieved_cases(retrieved_cases)
        effective_system_prompt = (system_prompt or "").strip() or DEFAULT_SYSTEM_PROMPT

        # Step 1: Intake Agent
        intake_messages = [
            {
                "role": "system",
                "content": (
                    "[ROLE: INTAKE_AGENT]\n"
                    "You are a clinical intake triage assistant. Extract a concise Subjective/Objective "
                    "summary, timeline, key risk factors, missing critical data, and immediate red flags "
                    "to screen. Do not invent findings not stated by the clinician/patient."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"{history_summary}"
                    f"Current patient presentation:\n{user_prompt}"
                ),
            },
        ]
        t0 = time.perf_counter()
        intake_output = await provider.generate(
            messages=intake_messages,
            model=model,
            temperature=temperature,
        )
        intake_ms = int((time.perf_counter() - t0) * 1000)
        trace.append(
            AgentTraceStep(
                agent_name="Intake Agent",
                role="Clinical Intake & Red-Flag Triage",
                output=intake_output,
                latency_ms=intake_ms,
            )
        )

        # Step 2: Diagnostician Agent
        rag_instruction = (
            f"\n\n{rag_block}\n\nCite relevant case IDs (e.g., CASE-MOCK-001) when they support or contrast "
            "with your differential."
            if rag_block
            else ""
        )
        diag_messages = [
            {
                "role": "system",
                "content": (
                    "[ROLE: DIAGNOSTICIAN_AGENT]\n"
                    "You are a clinical diagnostic reasoning assistant. Based on the patient presentation "
                    "and structured intake summary, propose a primary working diagnosis, ranked differential "
                    "diagnoses with clinical reasoning, and a targeted initial diagnostic workup.\n\n"
                    f"Clinical System Instructions:\n{effective_system_prompt}"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Patient presentation:\n{user_prompt}\n\n"
                    f"Intake Agent summary:\n{intake_output}"
                    f"{rag_instruction}"
                ),
            },
        ]
        t1 = time.perf_counter()
        diag_output = await provider.generate(
            messages=diag_messages,
            model=model,
            temperature=temperature,
        )
        diag_ms = int((time.perf_counter() - t1) * 1000)
        trace.append(
            AgentTraceStep(
                agent_name="Diagnostician Agent",
                role="Differential Diagnosis & Clinical Reasoning",
                output=diag_output,
                latency_ms=diag_ms,
            )
        )

        # Step 3: Verifier / Critic Agent
        verifier_rag_section = (
            f"\n\n{rag_block}\n\nVerify that diagnostic claims align with the retrieved clinical cases "
            "and note any discrepancies or placeholder-KB limitations."
            if rag_block
            else ""
        )
        verifier_messages = [
            {
                "role": "system",
                "content": (
                    "[ROLE: VERIFIER_AGENT]\n"
                    "You are a clinical verifier and safety critic. Review the Intake and Diagnostician "
                    "outputs for logical consistency, missed red flags, missing diagnostic tests, and "
                    "diagnostic uncertainties. Produce the final, clear, well-structured clinical "
                    "decision-support response in Markdown.\n\n"
                    f"Clinical System Instructions:\n{effective_system_prompt}"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Patient presentation:\n{user_prompt}\n\n"
                    f"Intake Agent output:\n{intake_output}\n\n"
                    f"Diagnostician Agent output:\n{diag_output}"
                    f"{verifier_rag_section}"
                ),
            },
        ]
        t2 = time.perf_counter()
        verifier_output = await provider.generate(
            messages=verifier_messages,
            model=model,
            temperature=temperature,
        )
        verifier_ms = int((time.perf_counter() - t2) * 1000)
        trace.append(
            AgentTraceStep(
                agent_name="Verifier / Critic Agent",
                role="Consistency Check, Red-Flag Audit & Final Synthesis",
                output=verifier_output,
                latency_ms=verifier_ms,
            )
        )

        return verifier_output, trace

    @staticmethod
    def _summarize_history(history: list[Message]) -> str:
        if not history:
            return ""
        recent = history[-4:]
        lines = ["Prior consultation context:"]
        for msg in recent:
            snippet = " ".join(msg.content.split())
            if len(snippet) > 240:
                snippet = snippet[:237] + "..."
            lines.append(f"- {msg.role}: {snippet}")
        return "\n".join(lines) + "\n\n"


class DiagnosisOrchestrator:
    """Routes clinical queries across the 2x2 RAG x Multi-Agent mode matrix."""

    def __init__(
        self,
        rag_retriever: RAGRetriever,
        multi_agent_pipeline: Optional[MultiAgentPipeline] = None,
    ) -> None:
        self.rag_retriever = rag_retriever
        self.multi_agent_pipeline = multi_agent_pipeline or MultiAgentPipeline()

    async def handle_query(
        self,
        provider: LLMProvider,
        model: str,
        temperature: float,
        user_prompt: str,
        history: list[Message],
        use_rag: bool,
        use_multi_agent: bool,
        top_k: int = 3,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
    ) -> OrchestrationResult:
        started = time.perf_counter()
        mode_used = _resolve_mode(use_rag=use_rag, use_multi_agent=use_multi_agent)
        effective_system_prompt = (system_prompt or "").strip() or DEFAULT_SYSTEM_PROMPT

        retrieved_cases: list[RetrievedCase] = []
        rag_is_placeholder: Optional[bool] = None
        if use_rag:
            retrieved_cases = self.rag_retriever.retrieve(query=user_prompt, top_k=top_k)
            rag_is_placeholder = self.rag_retriever.is_placeholder

        agent_trace: list[AgentTraceStep] = []
        if use_multi_agent:
            content, agent_trace = await self.multi_agent_pipeline.run(
                provider=provider,
                model=model,
                temperature=temperature,
                user_prompt=user_prompt,
                history=history,
                retrieved_cases=retrieved_cases,
                system_prompt=effective_system_prompt,
            )
        else:
            messages = self._build_single_agent_messages(
                user_prompt=user_prompt,
                history=history,
                retrieved_cases=retrieved_cases,
                system_prompt=effective_system_prompt,
            )
            content = await provider.generate(
                messages=messages,
                model=model,
                temperature=temperature,
            )

        total_latency_ms = int((time.perf_counter() - started) * 1000)

        return OrchestrationResult(
            content=content,
            mode_used=mode_used,
            model_used=model,
            provider_used=provider.provider_name,
            total_latency_ms=total_latency_ms,
            rag_is_placeholder=rag_is_placeholder,
            retrieved_cases=retrieved_cases,
            agent_trace=agent_trace,
        )

    @staticmethod
    def _build_single_agent_messages(
        user_prompt: str,
        history: list[Message],
        retrieved_cases: list[RetrievedCase],
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
    ) -> list[dict[str, str]]:
        effective_prompt = (system_prompt or "").strip() or DEFAULT_SYSTEM_PROMPT
        if retrieved_cases:
            rag_block = format_retrieved_cases(retrieved_cases)
            effective_prompt = (
                f"{effective_prompt}\n\n{rag_block}\n\n"
                "Ground your response in the retrieved clinical reference cases where relevant, "
                "citing case IDs (e.g., CASE-MOCK-001) and noting any differences from the current patient."
            )

        messages: list[dict[str, str]] = [{"role": "system", "content": effective_prompt}]
        messages.extend(_format_recent_history(history))
        messages.append({"role": "user", "content": user_prompt})
        return messages


def _resolve_mode(use_rag: bool, use_multi_agent: bool) -> ModeType:
    if use_rag and use_multi_agent:
        return "rag_multi_agent"
    if use_rag:
        return "rag"
    if use_multi_agent:
        return "multi_agent"
    return "direct"
