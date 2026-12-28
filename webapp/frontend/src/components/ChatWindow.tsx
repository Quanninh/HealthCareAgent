import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import {
  AlertTriangle,
  ArrowUp,
  BookOpen,
  GitBranch,
  Loader2,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Stethoscope,
  X,
} from 'lucide-react';
import type {
  HealthResponse,
  PendingTurn,
  SampleCase,
  SessionDetail,
  Settings,
} from '../types';
import { MessageBubble } from './MessageBubble';

const SAMPLE_CASES: SampleCase[] = [
  {
    id: 'dengue-febrile',
    label: 'Febrile Illness & Thrombocytopenia',
    tag: 'Infectious Disease',
    summary:
      '28yo with 4d high fever, retro-orbital pain, petechiae, platelets 68k, rising hematocrit.',
    prompt:
      '28-year-old patient presents with 4 days of high-grade fever (39.4°C), severe retro-orbital headache, myalgias, petechial rash on the lower extremities, and mild gingival bleeding. Labs show platelets 68,000/µL and hematocrit rising from 41% to 47%. Living in a tropical urban area during rainy season. Please provide a structured differential diagnosis, warning signs to monitor, and immediate workup and management.',
  },
  {
    id: 'cap-pneumonia',
    label: 'Community-Acquired Pneumonia',
    tag: 'Pulmonary',
    summary:
      '62yo with fever, rust-colored sputum, right pleuritic chest pain, SpO2 93%, RLL crackles.',
    prompt:
      '62-year-old former smoker presents with 3 days of fever (38.8°C), productive cough with rust-colored sputum, right-sided pleuritic chest pain, and dyspnea. Vitals: BP 118/74 mmHg, HR 104 bpm, RR 24/min, SpO2 93% on room air. Exam shows right lower lobe crackles and dullness to percussion. What is the most likely diagnosis, severity assessment (CURB-65), recommended diagnostic tests, and empiric therapy?',
  },
  {
    id: 'bacterial-meningitis',
    label: 'Acute Meningitis Red-Flag Case',
    tag: 'Emergency / Neuro',
    summary:
      '21yo with 12h severe headache, fever, photophobia, neck stiffness, confusion, purpura.',
    prompt:
      '21-year-old college student brought to the emergency department with 12 hours of sudden severe headache, fever (39.6°C), photophobia, neck stiffness, and progressive confusion. Exam reveals positive Kernig and Brudzinski signs plus faint non-blanching purpuric spots on the trunk. Vitals: BP 96/60 mmHg, HR 118 bpm, RR 22/min. Outline urgent diagnostic steps, red-flag considerations, and immediate empiric management.',
  },
];

interface ChatWindowProps {
  session: SessionDetail | null;
  settings: Settings;
  health: HealthResponse | null;
  backendOnline: boolean;
  pendingTurn: PendingTurn | null;
  isUpdatingToggle: boolean;
  errorMessage: string | null;
  onSendMessage: (content: string) => void;
  onToggleRag: () => void;
  onToggleMultiAgent: () => void;
  onOpenSettings: () => void;
  onSwitchToMock: () => void;
  onDismissError: () => void;
}

function getLoadingLabel(turn: PendingTurn): string {
  const suffix = turn.provider === 'mock' ? ' (Mock mode)…' : ' locally…';
  if (turn.use_rag && turn.use_multi_agent) {
    return `Running RAG + Multi-Agent${suffix}`;
  }
  if (turn.use_multi_agent) {
    return `Running Multi-Agent pipeline${suffix}`;
  }
  if (turn.use_rag) {
    return `Running RAG + Local Model${suffix}`;
  }
  return `Running Local Model${suffix}`;
}

export function ChatWindow({
  session,
  settings,
  health,
  backendOnline,
  pendingTurn,
  isUpdatingToggle,
  errorMessage,
  onSendMessage,
  onToggleRag,
  onToggleMultiAgent,
  onOpenSettings,
  onSwitchToMock,
  onDismissError,
}: ChatWindowProps) {
  const [inputValue, setInputValue] = useState('');
  const [dismissedOfflineNotice, setDismissedOfflineNotice] = useState(false);
  const bottomAnchorRef = useRef<HTMLDivElement | null>(null);
  const formRef = useRef<HTMLFormElement | null>(null);

  const isSending = pendingTurn !== null;
  const pendingUserPrompt = pendingTurn?.prompt ?? null;
  const messages = session?.messages ?? [];
  const hasMessages = messages.length > 0 || Boolean(pendingUserPrompt);
  const ragIsPlaceholder = health ? health.rag_is_placeholder : true;

  const ollamaOfflineNotice =
    !errorMessage &&
    !dismissedOfflineNotice &&
    backendOnline &&
    settings.provider === 'ollama' &&
    health !== null &&
    !health.ollama_connected;

  useEffect(() => {
    bottomAnchorRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages.length, pendingUserPrompt, isSending]);

  useEffect(() => {
    if (health?.ollama_connected || settings.provider === 'mock') {
      setDismissedOfflineNotice(false);
    }
  }, [health?.ollama_connected, settings.provider]);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = inputValue.trim();
    if (!trimmed || isSending) return;
    setInputValue('');
    onSendMessage(trimmed);
  };

  // IME-safe Enter-to-submit (Modern Web Guidance: isComposing + keyCode === 229)
  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      if (event.nativeEvent.isComposing || event.keyCode === 229) {
        return;
      }
      if (!isSending && inputValue.trim().length > 0) {
        formRef.current?.requestSubmit();
      }
    }
  };

  const handleSampleClick = (sample: SampleCase) => {
    if (isSending) return;
    onSendMessage(sample.prompt);
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-slate-50">
      {/* Scrollable conversation viewport */}
      <div className="min-h-0 flex-1 overflow-y-auto px-3 py-5 sm:px-6">
        <div className="mx-auto w-full max-w-3xl">
          {!hasMessages ? (
            <section
              aria-label="Clinical assistant welcome"
              className="mx-auto flex max-w-2xl flex-col items-center py-4 text-center sm:py-8"
            >
              <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-2xl bg-teal-600/10 text-teal-700 ring-1 ring-teal-600/20">
                <Stethoscope className="h-6 w-6" aria-hidden="true" />
              </div>

              <h2 className="text-xl font-semibold tracking-tight text-slate-900 sm:text-2xl">
                Local Clinical Diagnosis Assistant
              </h2>
              <p className="mt-2 max-w-xl text-sm leading-relaxed text-slate-600">
                Describe an anonymized clinical case to explore structured
                differential diagnoses, red-flag assessments, and workup plans
                running 100% locally on your machine.
              </p>

              <div className="mt-3 inline-flex flex-wrap items-center justify-center gap-2 text-xs text-slate-500">
                <span className="inline-flex items-center gap-1 rounded-full bg-white px-2.5 py-1 font-medium text-emerald-800 ring-1 ring-emerald-200">
                  <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                  No external API calls
                </span>
                <span className="inline-flex items-center gap-1 rounded-full bg-white px-2.5 py-1 font-medium text-slate-700 ring-1 ring-slate-200">
                  Toggle RAG &amp; Multi-Agent below
                </span>
              </div>

              {/* 3 one-click anonymized sample clinical cases */}
              <div className="mt-7 w-full text-left">
                <div className="mb-2.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-500">
                  <Sparkles className="h-3.5 w-3.5 text-teal-600" aria-hidden="true" />
                  <span>Try an Anonymized Sample Clinical Case</span>
                </div>

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  {SAMPLE_CASES.map((sample) => (
                    <button
                      key={sample.id}
                      type="button"
                      disabled={isSending}
                      onClick={() => handleSampleClick(sample)}
                      className="group flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-3.5 text-left shadow-2xs transition hover:border-teal-400 hover:bg-teal-50/30 hover:shadow-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-600 disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      <div>
                        <span className="inline-block rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-600 group-hover:bg-teal-100 group-hover:text-teal-800">
                          {sample.tag}
                        </span>
                        <div className="mt-2 text-sm font-semibold leading-snug text-slate-900">
                          {sample.label}
                        </div>
                        <p className="mt-1.5 text-xs leading-relaxed text-slate-600">
                          {sample.summary}
                        </p>
                      </div>
                      <span className="mt-3 inline-flex items-center gap-1 text-xs font-medium text-teal-700 group-hover:text-teal-800">
                        Run case
                        <span aria-hidden="true">→</span>
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            </section>
          ) : (
            <div className="space-y-4 pb-2" role="log" aria-live="polite">
              {messages.map((msg) => (
                <MessageBubble key={msg.id} message={msg} />
              ))}

              {/* Optimistic pending user prompt while waiting for local inference */}
              {pendingUserPrompt && (
                <div className="flex justify-end">
                  <div className="max-w-[90%] rounded-2xl rounded-tr-sm bg-teal-700/90 px-4 py-3 text-sm leading-relaxed text-white shadow-xs sm:max-w-[78%]">
                    <p className="whitespace-pre-wrap break-words">
                      {pendingUserPrompt}
                    </p>
                  </div>
                </div>
              )}

              {/* Active mode loading indicator */}
              {pendingTurn && (
                <div className="flex justify-start">
                  <div className="flex w-full max-w-xl items-start gap-2.5">
                    <div
                      className="mt-1 hidden h-7 w-7 shrink-0 items-center justify-center rounded-full bg-teal-50 text-teal-700 ring-1 ring-teal-200 sm:flex"
                      aria-hidden="true"
                    >
                      <Stethoscope className="h-3.5 w-3.5" />
                    </div>
                    <div className="flex-1 rounded-2xl rounded-tl-sm border border-teal-200/80 bg-white px-4 py-3.5 shadow-2xs">
                      <div className="flex items-center gap-2.5 text-sm font-medium text-slate-800">
                        <Loader2
                          className="h-4 w-4 shrink-0 animate-spin text-teal-600"
                          aria-hidden="true"
                        />
                        <span>{getLoadingLabel(pendingTurn)}</span>
                      </div>
                      {pendingTurn.use_multi_agent && (
                        <p className="mt-1.5 text-xs text-slate-500">
                          Pipeline: Intake → Diagnostician → Verifier
                          {pendingTurn.use_rag
                            ? ` (with Top-${pendingTurn.top_k} reference retrieval)`
                            : ''}
                        </p>
                      )}
                    </div>
                  </div>
                </div>
              )}
            </div>
          )}

          <div ref={bottomAnchorRef} />
        </div>
      </div>

      {/* Sticky bottom composer */}
      <div className="shrink-0 border-t border-slate-200 bg-white px-3 pb-3 pt-2.5 sm:px-6">
        <div className="mx-auto w-full max-w-3xl space-y-2">
          {/* Actionable error banner */}
          {errorMessage && (
            <div
              role="alert"
              className="flex flex-wrap items-start justify-between gap-2.5 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs text-rose-900"
            >
              <div className="flex min-w-0 flex-1 items-start gap-2">
                <AlertTriangle
                  className="mt-0.5 h-4 w-4 shrink-0 text-rose-600"
                  aria-hidden="true"
                />
                <div className="min-w-0">
                  <p className="font-semibold text-rose-950">
                    Unable to complete local inference
                  </p>
                  <p className="mt-0.5 break-words text-rose-800">
                    {errorMessage}
                  </p>
                </div>
              </div>
              <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                {backendOnline && settings.provider === 'ollama' && (
                  <button
                    type="button"
                    onClick={onSwitchToMock}
                    className="rounded-lg bg-white px-2.5 py-1 text-xs font-medium text-rose-900 ring-1 ring-rose-300 transition hover:bg-rose-100"
                  >
                    Switch to Mock
                  </button>
                )}
                <button
                  type="button"
                  onClick={onOpenSettings}
                  className="inline-flex items-center gap-1 rounded-lg bg-rose-700 px-2.5 py-1 text-xs font-medium text-white transition hover:bg-rose-800"
                >
                  <SlidersHorizontal className="h-3 w-3" aria-hidden="true" />
                  <span>Open Settings</span>
                </button>
                <button
                  type="button"
                  onClick={onDismissError}
                  aria-label="Dismiss error"
                  className="rounded-md p-1 text-rose-600 hover:bg-rose-100"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            </div>
          )}

          {/* Pre-flight notice if Ollama is unreachable while selected */}
          {ollamaOfflineNotice && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-950">
              <div className="flex min-w-0 flex-1 items-center gap-2">
                <AlertTriangle
                  className="h-4 w-4 shrink-0 text-amber-600"
                  aria-hidden="true"
                />
                <span className="truncate">
                  Local Ollama runtime is currently unreachable
                  {health?.ollama_error ? ` (${health.ollama_error})` : ''}.
                </span>
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                <button
                  type="button"
                  onClick={onSwitchToMock}
                  className="rounded-lg bg-white px-2 py-1 text-xs font-medium text-amber-900 ring-1 ring-amber-300 transition hover:bg-amber-100"
                >
                  Use Mock Mode
                </button>
                <button
                  type="button"
                  onClick={onOpenSettings}
                  className="rounded-lg bg-amber-700 px-2 py-1 text-xs font-medium text-white transition hover:bg-amber-800"
                >
                  Settings
                </button>
                <button
                  type="button"
                  onClick={() => setDismissedOfflineNotice(true)}
                  aria-label="Dismiss Ollama notice"
                  className="rounded p-1 text-amber-700 hover:bg-amber-100"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            </div>
          )}

          {/* Quick inline RAG & Multi-Agent toggle pills synced with Settings */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                aria-pressed={settings.use_rag}
                disabled={isSending || isUpdatingToggle}
                onClick={onToggleRag}
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-teal-600 disabled:opacity-60 ${
                  settings.use_rag
                    ? ragIsPlaceholder
                      ? 'border-amber-300 bg-amber-50 text-amber-900 hover:bg-amber-100'
                      : 'border-teal-300 bg-teal-50 text-teal-900 hover:bg-teal-100'
                    : 'border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100'
                }`}
              >
                <BookOpen className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>RAG</span>
                {settings.use_rag && (
                  <span className="rounded bg-white/80 px-1 text-[10px] font-semibold">
                    {ragIsPlaceholder ? `Stub · K=${settings.top_k}` : `K=${settings.top_k}`}
                  </span>
                )}
              </button>

              <button
                type="button"
                aria-pressed={settings.use_multi_agent}
                disabled={isSending || isUpdatingToggle}
                onClick={onToggleMultiAgent}
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-teal-600 disabled:opacity-60 ${
                  settings.use_multi_agent
                    ? 'border-teal-300 bg-teal-50 text-teal-900 hover:bg-teal-100'
                    : 'border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100'
                }`}
              >
                <GitBranch className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>Multi-Agent</span>
                {settings.use_multi_agent && (
                  <span className="rounded bg-white/80 px-1 text-[10px] font-semibold text-teal-800">
                    3-step
                  </span>
                )}
              </button>
            </div>

            <button
              type="button"
              onClick={onOpenSettings}
              className="hidden max-w-[220px] items-center gap-1 truncate rounded-full px-2 py-0.5 text-[11px] text-slate-500 transition hover:bg-slate-100 hover:text-slate-800 sm:inline-flex"
              title="Configure local model & pipeline settings"
            >
              <span className="truncate font-mono">
                {settings.provider === 'mock'
                  ? `mock · ${settings.model_name}`
                  : settings.model_name}
              </span>
            </button>
          </div>

          {/* Prompt composer form */}
          <form
            ref={formRef}
            onSubmit={handleSubmit}
            className="flex items-end gap-2 rounded-2xl border border-slate-300 bg-slate-50/70 p-2 shadow-2xs transition focus-within:border-teal-600 focus-within:bg-white focus-within:ring-2 focus-within:ring-teal-600/15"
          >
            <label htmlFor="clinical-prompt-input" className="sr-only">
              Enter anonymized clinical presentation or diagnostic question
            </label>
            <textarea
              id="clinical-prompt-input"
              rows={1}
              value={inputValue}
              onChange={(event) => setInputValue(event.target.value)}
              onKeyDown={handleKeyDown}
              disabled={isSending}
              placeholder="Describe anonymized symptoms, vitals, labs, or clinical question… (Enter to send, Shift+Enter for newline)"
              className="chat-textarea resize-none bg-transparent px-2 py-1.5 text-sm leading-relaxed text-slate-900 placeholder:text-slate-400 focus:outline-none disabled:opacity-60"
            />
            <button
              type="submit"
              disabled={isSending || inputValue.trim().length === 0}
              aria-label="Send message"
              className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-teal-700 text-white shadow-xs transition hover:bg-teal-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-600 disabled:cursor-not-allowed disabled:bg-slate-300 disabled:text-slate-500"
            >
              {isSending ? (
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              ) : (
                <ArrowUp className="h-4 w-4" aria-hidden="true" />
              )}
            </button>
          </form>

          {/* Subtle clinical decision-support disclaimer */}
          <p className="text-center text-[11px] leading-snug text-slate-500">
            For clinical decision support &amp; research only — not a substitute
            for professional medical judgment. Avoid entering patient-identifying
            information (PII).
          </p>
        </div>
      </div>
    </div>
  );
}
