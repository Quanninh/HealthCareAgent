import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  AlertCircle,
  BookOpen,
  ChevronRight,
  Clock,
  GitBranch,
} from 'lucide-react';
import type { ChatMode, Message } from '../types';

interface TraceAccordionProps {
  message: Message;
}

function formatModeLabel(mode: ChatMode | null): string {
  switch (mode) {
    case 'rag':
      return 'RAG';
    case 'multi_agent':
      return 'Multi-Agent';
    case 'rag_multi_agent':
      return 'RAG + Multi-Agent';
    case 'direct':
      return 'Direct';
    default:
      return 'Local';
  }
}

function formatScore(score: number): string {
  if (!Number.isFinite(score)) return '—';
  if (score >= 0 && score <= 1) {
    return `${Math.round(score * 100)}% match`;
  }
  return `Score ${score.toFixed(2)}`;
}

function formatLatency(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms)) return '';
  if (ms >= 1000) {
    return `${(ms / 1000).toFixed(2)}s (${Math.round(ms)} ms)`;
  }
  return `${Math.round(ms)} ms`;
}

export function TraceAccordion({ message }: TraceAccordionProps) {
  const hasRag =
    message.retrieved_cases.length > 0 ||
    message.mode_used === 'rag' ||
    message.mode_used === 'rag_multi_agent';

  const hasMultiAgent =
    message.agent_trace.length > 0 ||
    message.mode_used === 'multi_agent' ||
    message.mode_used === 'rag_multi_agent';

  if (!hasRag && !hasMultiAgent) {
    return null;
  }

  const ragIsPlaceholder =
    Boolean(message.rag_is_placeholder) ||
    message.retrieved_cases.some((item) => item.is_placeholder);

  return (
    <div className="mt-3 space-y-2 border-t border-slate-100 pt-3">
      {/* Retrieved Reference Cases accordion */}
      {hasRag && (
        <details className="group/rag rounded-xl border border-slate-200 bg-slate-50/70">
          <summary className="flex cursor-pointer select-none flex-wrap items-center gap-2 px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100/70">
            <ChevronRight
              className="h-3.5 w-3.5 shrink-0 text-slate-500 transition-transform duration-200 group-open/rag:rotate-90"
              aria-hidden="true"
            />
            <BookOpen
              className="h-3.5 w-3.5 shrink-0 text-teal-700"
              aria-hidden="true"
            />
            <span className="font-semibold text-slate-800">
              Retrieved Reference Cases
            </span>
            <span className="rounded-full bg-slate-200/80 px-2 py-0.5 text-[11px] font-medium text-slate-700">
              {message.retrieved_cases.length}
            </span>
            {ragIsPlaceholder && (
              <span className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                <AlertCircle className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span>Placeholder KB</span>
              </span>
            )}
          </summary>

          <div className="space-y-2.5 border-t border-slate-200/80 px-3 py-3">
            {ragIsPlaceholder && (
              <p className="rounded-lg border border-amber-200/80 bg-amber-50/80 px-2.5 py-1.5 text-[11px] leading-relaxed text-amber-900">
                Using local placeholder reference cases for MVP testing until
                the finalized clinical RAG knowledge base is connected.
              </p>
            )}

            {message.retrieved_cases.length === 0 ? (
              <p className="text-xs text-slate-500">
                No reference cases were retrieved for this query.
              </p>
            ) : (
              <div className="space-y-2">
                {message.retrieved_cases.map((item) => (
                  <article
                    key={item.case_id}
                    className="rounded-lg border border-slate-200 bg-white p-2.5 shadow-2xs"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                      <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                        <span className="text-xs font-semibold text-slate-900">
                          {item.title}
                        </span>
                        <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
                          {item.case_id}
                        </span>
                        {item.is_placeholder && (
                          <span className="rounded-full bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-800">
                            Placeholder KB
                          </span>
                        )}
                      </div>
                      <span className="shrink-0 rounded-full bg-teal-50 px-2 py-0.5 text-[11px] font-semibold text-teal-800 ring-1 ring-teal-200/70">
                        {formatScore(item.score)}
                      </span>
                    </div>

                    <div className="mt-1.5 text-xs text-slate-700">
                      <span className="font-medium text-slate-500">
                        Reference Diagnosis:{' '}
                      </span>
                      <span className="font-medium text-slate-900">
                        {item.diagnosis}
                      </span>
                    </div>

                    <p className="mt-1.5 text-xs leading-relaxed text-slate-600">
                      {item.snippet}
                    </p>
                  </article>
                ))}
              </div>
            )}
          </div>
        </details>
      )}

      {/* Multi-Agent Reasoning Trace accordion */}
      {hasMultiAgent && (
        <details className="group/trace rounded-xl border border-slate-200 bg-slate-50/70">
          <summary className="flex cursor-pointer select-none flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100/70">
            <span className="flex flex-wrap items-center gap-2">
              <ChevronRight
                className="h-3.5 w-3.5 shrink-0 text-slate-500 transition-transform duration-200 group-open/trace:rotate-90"
                aria-hidden="true"
              />
              <GitBranch
                className="h-3.5 w-3.5 shrink-0 text-teal-700"
                aria-hidden="true"
              />
              <span className="font-semibold text-slate-800">
                Multi-Agent Reasoning Trace
              </span>
              <span className="rounded-full bg-teal-50 px-2 py-0.5 text-[11px] font-medium text-teal-800 ring-1 ring-teal-200/70">
                {formatModeLabel(message.mode_used)}
              </span>
              <span className="rounded-full bg-slate-200/80 px-2 py-0.5 text-[11px] text-slate-700">
                {message.agent_trace.length}{' '}
                {message.agent_trace.length === 1 ? 'step' : 'steps'}
              </span>
            </span>

            {message.total_latency_ms !== null && (
              <span className="inline-flex items-center gap-1 text-[11px] text-slate-500">
                <Clock className="h-3 w-3" aria-hidden="true" />
                <span>Total {formatLatency(message.total_latency_ms)}</span>
              </span>
            )}
          </summary>

          <div className="space-y-2 border-t border-slate-200/80 px-3 py-3">
            <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-500">
              <span>Pipeline:</span>
              {message.agent_trace.length > 0 ? (
                message.agent_trace.map((step, index) => (
                  <span
                    key={`${step.agent_name}-${index}`}
                    className="inline-flex items-center gap-1.5"
                  >
                    <span className="rounded bg-white px-1.5 py-0.5 font-medium text-slate-700 ring-1 ring-slate-200">
                      {step.agent_name}
                    </span>
                    {index < message.agent_trace.length - 1 && (
                      <span aria-hidden="true">→</span>
                    )}
                  </span>
                ))
              ) : (
                <span>Intake → Diagnostician → Verifier</span>
              )}
            </div>

            {message.agent_trace.length === 0 ? (
              <p className="text-xs text-slate-500">
                No agent step traces were returned for this message.
              </p>
            ) : (
              <div className="space-y-2">
                {message.agent_trace.map((step, index) => (
                  <details
                    key={`${step.agent_name}-${index}`}
                    className="group/step rounded-lg border border-slate-200 bg-white shadow-2xs"
                  >
                    <summary className="flex cursor-pointer select-none flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs hover:bg-slate-50">
                      <span className="flex min-w-0 flex-wrap items-center gap-2">
                        <ChevronRight
                          className="h-3.5 w-3.5 shrink-0 text-slate-400 transition-transform duration-200 group-open/step:rotate-90"
                          aria-hidden="true"
                        />
                        <span className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-teal-600/10 text-[11px] font-semibold text-teal-800">
                          {index + 1}
                        </span>
                        <span className="font-semibold text-slate-900">
                          {step.agent_name}
                        </span>
                        <span className="rounded-md bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600">
                          {step.role}
                        </span>
                      </span>

                      <span className="shrink-0 font-mono text-[11px] text-slate-500">
                        {Math.round(step.latency_ms)} ms
                      </span>
                    </summary>

                    <div className="border-t border-slate-100 px-3 py-2.5">
                      <div className="clinical-markdown text-xs">
                        <ReactMarkdown remarkPlugins={[remarkGfm]}>
                          {step.output}
                        </ReactMarkdown>
                      </div>
                    </div>
                  </details>
                ))}
              </div>
            )}
          </div>
        </details>
      )}
    </div>
  );
}
