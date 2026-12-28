import { useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Check, Clock, Copy, Stethoscope, User } from 'lucide-react';
import type { ChatMode, Message } from '../types';
import { TraceAccordion } from './TraceAccordion';

interface MessageBubbleProps {
  message: Message;
}

function getModeBadge(mode: ChatMode | null): { label: string; className: string } {
  switch (mode) {
    case 'rag_multi_agent':
      return {
        label: 'RAG + Multi-Agent',
        className: 'border-teal-200 bg-teal-50 text-teal-800',
      };
    case 'multi_agent':
      return {
        label: 'Multi-Agent',
        className: 'border-cyan-200 bg-cyan-50 text-cyan-800',
      };
    case 'rag':
      return {
        label: 'RAG',
        className: 'border-amber-200 bg-amber-50 text-amber-800',
      };
    case 'direct':
      return {
        label: 'Direct',
        className: 'border-slate-200 bg-slate-100 text-slate-700',
      };
    default:
      return {
        label: 'Local',
        className: 'border-slate-200 bg-slate-100 text-slate-700',
      };
  }
}

async function copyText(text: string): Promise<boolean> {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Fallback below
    }
  }
  try {
    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.style.position = 'fixed';
    textarea.style.opacity = '0';
    document.body.appendChild(textarea);
    textarea.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(textarea);
    return ok;
  } catch {
    return false;
  }
}

export function MessageBubble({ message }: MessageBubbleProps) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    const ok = await copyText(message.content);
    if (ok) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    }
  };

  if (message.role === 'user') {
    return (
      <div className="flex justify-end">
        <div className="flex max-w-[90%] items-start gap-2.5 sm:max-w-[78%]">
          <div className="rounded-2xl rounded-tr-sm bg-teal-700 px-4 py-3 text-sm leading-relaxed text-white shadow-xs">
            <p className="whitespace-pre-wrap break-words">{message.content}</p>
          </div>
          <div
            className="mt-0.5 hidden h-7 w-7 shrink-0 items-center justify-center rounded-full bg-slate-200 text-slate-600 sm:flex"
            aria-hidden="true"
          >
            <User className="h-3.5 w-3.5" />
          </div>
        </div>
      </div>
    );
  }

  const modeBadge = getModeBadge(message.mode_used);
  const latencyText =
    message.total_latency_ms !== null
      ? message.total_latency_ms >= 1000
        ? `${(message.total_latency_ms / 1000).toFixed(1)}s`
        : `${Math.round(message.total_latency_ms)} ms`
      : null;

  return (
    <div className="flex justify-start">
      <div className="flex w-full max-w-3xl items-start gap-2.5">
        <div
          className="mt-1 hidden h-7 w-7 shrink-0 items-center justify-center rounded-full bg-teal-50 text-teal-700 ring-1 ring-teal-200 sm:flex"
          aria-hidden="true"
        >
          <Stethoscope className="h-3.5 w-3.5" />
        </div>

        <div className="min-w-0 flex-1 rounded-2xl rounded-tl-sm border border-slate-200/90 bg-white px-4 py-3.5 shadow-2xs">
          {/* Assistant metadata & Copy button */}
          <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2">
            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <span
                className={`rounded-full border px-2 py-0.5 font-medium ${modeBadge.className}`}
              >
                {modeBadge.label}
              </span>

              {message.model_used && (
                <span className="max-w-[180px] truncate rounded-full bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-600">
                  {message.provider_used === 'mock'
                    ? `mock · ${message.model_used}`
                    : message.model_used}
                </span>
              )}

              {latencyText && (
                <span className="inline-flex items-center gap-1 text-slate-500">
                  <Clock className="h-3 w-3" aria-hidden="true" />
                  <span>{latencyText}</span>
                </span>
              )}
            </div>

            <button
              type="button"
              onClick={handleCopy}
              aria-label={copied ? 'Copied response' : 'Copy response'}
              className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-600 transition hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-teal-600"
            >
              {copied ? (
                <>
                  <Check className="h-3 w-3 text-emerald-600" aria-hidden="true" />
                  <span className="text-emerald-700">Copied</span>
                </>
              ) : (
                <>
                  <Copy className="h-3 w-3" aria-hidden="true" />
                  <span>Copy</span>
                </>
              )}
            </button>
          </div>

          {/* Markdown response */}
          <div className="clinical-markdown">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>
              {message.content}
            </ReactMarkdown>
          </div>

          {/* Collapsible RAG + Multi-Agent inspection accordions */}
          <TraceAccordion message={message} />
        </div>
      </div>
    </div>
  );
}
