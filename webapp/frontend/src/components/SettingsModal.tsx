import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import {
  AlertCircle,
  BookOpen,
  CheckCircle2,
  Cpu,
  FileText,
  GitBranch,
  Loader2,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  X,
  XCircle,
} from 'lucide-react';
import { api, ApiError } from '../api';
import type {
  HealthResponse,
  Provider,
  Settings,
  SettingsUpdate,
  TestConnectionResponse,
} from '../types';

interface SettingsModalProps {
  isOpen: boolean;
  settings: Settings;
  health: HealthResponse | null;
  isRefreshingHealth: boolean;
  onClose: () => void;
  onSave: (patch: SettingsUpdate) => Promise<void>;
  onRefreshHealth: () => Promise<void>;
}

const TOP_K_OPTIONS = [1, 2, 3, 4, 5];

export function SettingsModal({
  isOpen,
  settings,
  health,
  isRefreshingHealth,
  onClose,
  onSave,
  onRefreshHealth,
}: SettingsModalProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const titleId = useId();
  const urlInputId = useId();
  const modelSelectId = useId();
  const modelInputId = useId();
  const tempInputId = useId();
  const systemPromptId = useId();
  const systemPromptErrorId = useId();

  const [draft, setDraft] = useState<Settings>(settings);
  const [isSaving, setIsSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [systemPromptError, setSystemPromptError] = useState<string | null>(
    null,
  );

  const [isTesting, setIsTesting] = useState(false);
  const [testResult, setTestResult] = useState<TestConnectionResponse | null>(
    null,
  );
  const [testError, setTestError] = useState<string | null>(null);

  const wasOpenRef = useRef(false);
  const prevSettingsModelRef = useRef(settings.model_name);

  // Sync draft when modal transitions from closed -> open
  useEffect(() => {
    if (isOpen && !wasOpenRef.current) {
      setDraft(settings);
      setSaveError(null);
      setSystemPromptError(null);
      setTestResult(null);
      setTestError(null);
    }
    wasOpenRef.current = isOpen;
  }, [isOpen, settings]);

  // If backend auto-selects a model on Refresh while modal is open, sync draft only if unchanged
  useEffect(() => {
    if (isOpen && settings.model_name !== prevSettingsModelRef.current) {
      const previousBackendModel = prevSettingsModelRef.current;
      setDraft((prev) =>
        prev.model_name === previousBackendModel
          ? { ...prev, model_name: settings.model_name }
          : prev,
      );
    }
    prevSettingsModelRef.current = settings.model_name;
  }, [isOpen, settings.model_name]);

  // Native <dialog> modal lifecycle
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (isOpen && !dialog.open) {
      dialog.showModal();
    } else if (!isOpen && dialog.open) {
      dialog.close();
    }
  }, [isOpen]);

  // Progressive fallback for closedby="any" where HTMLDialogElement.prototype.closedBy is unsupported
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || 'closedBy' in HTMLDialogElement.prototype) return;

    const isOutside = (event: PointerEvent) => {
      const rect = dialog.getBoundingClientRect();
      return (
        event.clientX < rect.left ||
        event.clientX > rect.right ||
        event.clientY < rect.top ||
        event.clientY > rect.bottom
      );
    };

    let pressedOutside = false;
    const onPointerDown = (event: PointerEvent) => {
      pressedOutside = isOutside(event);
    };
    const onPointerUp = (event: PointerEvent) => {
      if (pressedOutside && isOutside(event)) {
        dialog.close();
      }
      pressedOutside = false;
    };

    dialog.addEventListener('pointerdown', onPointerDown);
    dialog.addEventListener('pointerup', onPointerUp);
    return () => {
      dialog.removeEventListener('pointerdown', onPointerDown);
      dialog.removeEventListener('pointerup', onPointerUp);
    };
  }, []);

  const availableModels = health?.available_models ?? [];
  const ragIsPlaceholder = health ? health.rag_is_placeholder : true;
  const selectedDropdownModel = availableModels.includes(draft.model_name)
    ? draft.model_name
    : '';

  const handleProviderChange = (provider: Provider) => {
    setDraft((prev) => ({ ...prev, provider }));
    setTestResult(null);
    setTestError(null);
    setSaveError(null);
  };

  const handleTestConnection = async () => {
    setIsTesting(true);
    setTestResult(null);
    setTestError(null);
    try {
      const result = await api.testConnection({
        provider: draft.provider,
        ollama_url: draft.ollama_url.trim(),
        model_name: draft.model_name.trim(),
      });
      setTestResult(result);
    } catch (error) {
      const message =
        error instanceof ApiError
          ? error.detail
          : 'Failed to test local runtime connection.';
      setTestError(message);
    } finally {
      setIsTesting(false);
    }
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const cleanedSystemPrompt = draft.system_prompt.trim();
    if (!cleanedSystemPrompt) {
      setSystemPromptError('System prompt cannot be empty.');
      setSaveError(null);
      return;
    }

    const patch: SettingsUpdate = {};
    const trimmedUrl = draft.ollama_url.trim();
    const trimmedModel = draft.model_name.trim();

    if (draft.provider !== settings.provider) {
      patch.provider = draft.provider;
    }
    if (trimmedUrl !== settings.ollama_url) {
      patch.ollama_url = trimmedUrl;
    }
    if (trimmedModel !== settings.model_name) {
      patch.model_name = trimmedModel;
    }
    if (draft.use_rag !== settings.use_rag) {
      patch.use_rag = draft.use_rag;
    }
    if (draft.use_multi_agent !== settings.use_multi_agent) {
      patch.use_multi_agent = draft.use_multi_agent;
    }
    if (draft.top_k !== settings.top_k) {
      patch.top_k = draft.top_k;
    }
    if (draft.temperature !== settings.temperature) {
      patch.temperature = draft.temperature;
    }
    if (cleanedSystemPrompt !== settings.system_prompt) {
      patch.system_prompt = cleanedSystemPrompt;
    }

    if (Object.keys(patch).length === 0) {
      onClose();
      return;
    }

    setIsSaving(true);
    setSaveError(null);
    setSystemPromptError(null);
    try {
      await onSave(patch);
      onClose();
    } catch (error) {
      const message =
        error instanceof ApiError
          ? error.detail
          : 'Could not save settings. Please check your inputs.';
      setSaveError(message);
    } finally {
      setIsSaving(false);
    }
  };

  const defaultSystemPrompt =
    settings.default_system_prompt || draft.default_system_prompt;
  const isDefaultSystemPrompt = draft.system_prompt === defaultSystemPrompt;

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      onClose={onClose}
      {...({ closedby: 'any' } as Record<string, string>)}
      className="m-auto max-h-[90dvh] w-[min(94vw,40rem)] overflow-hidden rounded-2xl border border-slate-200 bg-white p-0 text-slate-900 shadow-2xl"
    >
      <form onSubmit={handleSubmit} className="flex max-h-[90dvh] flex-col">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
          <div>
            <h1
              id={titleId}
              className="text-base font-semibold tracking-tight text-slate-900"
            >
              Settings &amp; Local Runtime
            </h1>
            <p className="mt-0.5 text-xs text-slate-500">
              Configure RAG, Multi-Agent reasoning, and your localhost model
              provider.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close settings"
            className="rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
          >
            <X className="h-4.5 w-4.5" aria-hidden="true" />
          </button>
        </div>

        {/* Scrollable body */}
        <div className="flex-1 space-y-5 overflow-y-auto px-5 py-4">
          {/* Section 1: Reasoning & Retrieval Pipeline */}
          <section className="space-y-3">
            <div className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Clinical Reasoning Pipeline
            </div>

            {/* RAG Toggle Card */}
            <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <BookOpen
                      className="h-4 w-4 shrink-0 text-teal-700"
                      aria-hidden="true"
                    />
                    <span className="text-sm font-semibold text-slate-900">
                      Include RAG in response process
                    </span>
                    <span
                      className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium ${
                        ragIsPlaceholder
                          ? 'border-amber-200 bg-amber-50 text-amber-800'
                          : 'border-emerald-200 bg-emerald-50 text-emerald-800'
                      }`}
                    >
                      <AlertCircle className="h-3 w-3" aria-hidden="true" />
                      {ragIsPlaceholder
                        ? 'Placeholder KB Mode'
                        : 'Knowledge Base Ready'}
                    </span>
                  </div>
                  <p className="mt-1 text-xs leading-relaxed text-slate-600">
                    {ragIsPlaceholder
                      ? 'Retrieves anonymized placeholder clinical cases locally until the finalized RAG dataset is integrated.'
                      : 'Retrieves relevant clinical reference cases from the local knowledge base.'}
                  </p>
                </div>

                <button
                  type="button"
                  role="switch"
                  aria-checked={draft.use_rag}
                  aria-label="Include RAG in response process"
                  onClick={() =>
                    setDraft((prev) => ({ ...prev, use_rag: !prev.use_rag }))
                  }
                  className={`relative mt-0.5 inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-600 ${
                    draft.use_rag ? 'bg-teal-600' : 'bg-slate-300'
                  }`}
                >
                  <span
                    className={`inline-block h-4.5 w-4.5 transform rounded-full bg-white shadow-xs transition-transform ${
                      draft.use_rag ? 'translate-x-5.5' : 'translate-x-0.5'
                    }`}
                  />
                </button>
              </div>

              {/* Top-K Selector */}
              <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-slate-200/80 pt-3">
                <div>
                  <span className="text-xs font-medium text-slate-700">
                    Retrieved Reference Cases (Top-K)
                  </span>
                  <p className="text-[11px] text-slate-500">
                    Number of reference cases injected into the clinical prompt.
                  </p>
                </div>
                <div
                  className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5"
                  role="group"
                  aria-label="Top-K retrieved cases"
                >
                  {TOP_K_OPTIONS.map((k) => {
                    const active = draft.top_k === k;
                    return (
                      <button
                        key={k}
                        type="button"
                        disabled={!draft.use_rag}
                        onClick={() =>
                          setDraft((prev) => ({ ...prev, top_k: k }))
                        }
                        className={`h-7 w-8 rounded-md text-xs font-semibold transition disabled:cursor-not-allowed disabled:opacity-45 ${
                          active
                            ? 'bg-teal-700 text-white shadow-2xs'
                            : 'text-slate-600 hover:bg-slate-100'
                        }`}
                      >
                        {k}
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>

            {/* Multi-Agent Toggle Card */}
            <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <GitBranch
                      className="h-4 w-4 shrink-0 text-teal-700"
                      aria-hidden="true"
                    />
                    <span className="text-sm font-semibold text-slate-900">
                      Include Multi-Agent reasoning
                    </span>
                  </div>
                  <p className="mt-1 text-xs leading-relaxed text-slate-600">
                    Runs a structured 3-step local pipeline:{' '}
                    <span className="font-medium text-slate-800">
                      Intake → Diagnostician → Verifier
                    </span>
                    , with expandable reasoning traces under each response.
                  </p>
                </div>

                <button
                  type="button"
                  role="switch"
                  aria-checked={draft.use_multi_agent}
                  aria-label="Include Multi-Agent reasoning"
                  onClick={() =>
                    setDraft((prev) => ({
                      ...prev,
                      use_multi_agent: !prev.use_multi_agent,
                    }))
                  }
                  className={`relative mt-0.5 inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-600 ${
                    draft.use_multi_agent ? 'bg-teal-600' : 'bg-slate-300'
                  }`}
                >
                  <span
                    className={`inline-block h-4.5 w-4.5 transform rounded-full bg-white shadow-xs transition-transform ${
                      draft.use_multi_agent
                        ? 'translate-x-5.5'
                        : 'translate-x-0.5'
                    }`}
                  />
                </button>
              </div>
            </div>
          </section>

          {/* Section 2: Local Model Configuration */}
          <section className="space-y-3.5 border-t border-slate-200 pt-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-500">
                <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Local Model Configuration</span>
              </div>
              <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-800">
                <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                Localhost Only Enforced
              </span>
            </div>

            {/* Provider Selector */}
            <div>
              <span className="block text-xs font-medium text-slate-700">
                Inference Provider
              </span>
              <div className="mt-1.5 grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => handleProviderChange('ollama')}
                  className={`rounded-xl border px-3 py-2 text-left transition ${
                    draft.provider === 'ollama'
                      ? 'border-teal-600 bg-teal-50/70 ring-1 ring-teal-600/20'
                      : 'border-slate-200 bg-white hover:bg-slate-50'
                  }`}
                >
                  <div className="text-xs font-semibold text-slate-900">
                    Ollama (Local SLM)
                  </div>
                  <div className="mt-0.5 text-[11px] text-slate-500">
                    Connect to local Ollama on 127.0.0.1
                  </div>
                </button>

                <button
                  type="button"
                  onClick={() => handleProviderChange('mock')}
                  className={`rounded-xl border px-3 py-2 text-left transition ${
                    draft.provider === 'mock'
                      ? 'border-indigo-600 bg-indigo-50/70 ring-1 ring-indigo-600/20'
                      : 'border-slate-200 bg-white hover:bg-slate-50'
                  }`}
                >
                  <div className="text-xs font-semibold text-slate-900">
                    Mock Provider
                  </div>
                  <div className="mt-0.5 text-[11px] text-slate-500">
                    Deterministic local test responses
                  </div>
                </button>
              </div>
            </div>

            {/* Ollama URL */}
            <div>
              <label
                htmlFor={urlInputId}
                className="block text-xs font-medium text-slate-700"
              >
                Ollama Localhost URL
              </label>
              <input
                id={urlInputId}
                type="url"
                value={draft.ollama_url}
                onChange={(event) => {
                  setDraft((prev) => ({
                    ...prev,
                    ollama_url: event.target.value,
                  }));
                  setSaveError(null);
                  setTestError(null);
                }}
                placeholder="http://127.0.0.1:11434"
                className="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 font-mono text-xs text-slate-900 placeholder:text-slate-400 focus:border-teal-600 focus:outline-none focus:ring-2 focus:ring-teal-600/15"
              />
              <p className="mt-1 text-[11px] text-slate-500">
                Only <code className="font-mono">127.0.0.1</code> or{' '}
                <code className="font-mono">localhost</code> URLs are accepted
                to protect patient confidentiality.
              </p>
            </div>

            {/* Model Selection: Auto-discovered Dropdown + Manual Fallback */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <div className="flex items-center justify-between gap-2">
                  <label
                    htmlFor={modelSelectId}
                    className="block text-xs font-medium text-slate-700"
                  >
                    Detected Ollama Models
                  </label>
                  <button
                    type="button"
                    onClick={() => void onRefreshHealth()}
                    disabled={isRefreshingHealth}
                    className="inline-flex items-center gap-1 text-[11px] font-medium text-teal-700 hover:text-teal-800 disabled:opacity-50"
                  >
                    <RefreshCw
                      className={`h-3 w-3 ${isRefreshingHealth ? 'animate-spin' : ''}`}
                      aria-hidden="true"
                    />
                    Refresh
                  </button>
                </div>
                <select
                  id={modelSelectId}
                  value={selectedDropdownModel}
                  onChange={(event) => {
                    const value = event.target.value;
                    if (value) {
                      setDraft((prev) => ({ ...prev, model_name: value }));
                      setTestResult(null);
                      setTestError(null);
                    }
                  }}
                  className="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 focus:border-teal-600 focus:outline-none focus:ring-2 focus:ring-teal-600/15"
                >
                  <option value="">
                    {availableModels.length > 0
                      ? 'Select a local model…'
                      : 'No local Ollama models detected'}
                  </option>
                  {availableModels.map((model) => (
                    <option key={model} value={model}>
                      {model}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label
                  htmlFor={modelInputId}
                  className="block text-xs font-medium text-slate-700"
                >
                  Model Name (Manual Input Fallback)
                </label>
                <input
                  id={modelInputId}
                  type="text"
                  value={draft.model_name}
                  onChange={(event) => {
                    setDraft((prev) => ({
                      ...prev,
                      model_name: event.target.value,
                    }));
                    setTestResult(null);
                    setTestError(null);
                  }}
                  placeholder="e.g. llama3.2:3b or qwen2.5:7b"
                  className="mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 font-mono text-xs text-slate-900 placeholder:text-slate-400 focus:border-teal-600 focus:outline-none focus:ring-2 focus:ring-teal-600/15"
                />
              </div>
            </div>

            {/* Temperature */}
            <div>
              <div className="flex items-center justify-between">
                <label
                  htmlFor={tempInputId}
                  className="text-xs font-medium text-slate-700"
                >
                  Temperature
                </label>
                <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs font-semibold text-slate-700">
                  {draft.temperature.toFixed(1)}
                </span>
              </div>
              <input
                id={tempInputId}
                type="range"
                min={0}
                max={1}
                step={0.1}
                value={draft.temperature}
                onChange={(event) =>
                  setDraft((prev) => ({
                    ...prev,
                    temperature: Number(event.target.value),
                  }))
                }
                className="mt-1.5 w-full accent-teal-600"
              />
              <div className="flex justify-between text-[10px] text-slate-400">
                <span>0.0 (Deterministic)</span>
                <span>1.0 (Exploratory)</span>
              </div>
            </div>

            {/* Test Connection button + live feedback */}
            <div className="space-y-2 pt-1">
              <button
                type="button"
                onClick={handleTestConnection}
                disabled={isTesting}
                className="inline-flex items-center gap-2 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-800 shadow-2xs transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-600 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {isTesting ? (
                  <Loader2
                    className="h-3.5 w-3.5 animate-spin text-teal-600"
                    aria-hidden="true"
                  />
                ) : (
                  <Cpu className="h-3.5 w-3.5 text-teal-700" aria-hidden="true" />
                )}
                <span>{isTesting ? 'Testing Connection…' : 'Test Connection'}</span>
              </button>

              {testResult && (
                <div
                  role="status"
                  className={`flex items-start gap-2 rounded-xl border px-3 py-2.5 text-xs ${
                    testResult.ok
                      ? 'border-emerald-200 bg-emerald-50 text-emerald-900'
                      : 'border-rose-200 bg-rose-50 text-rose-900'
                  }`}
                >
                  {testResult.ok ? (
                    <CheckCircle2
                      className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600"
                      aria-hidden="true"
                    />
                  ) : (
                    <XCircle
                      className="mt-0.5 h-4 w-4 shrink-0 text-rose-600"
                      aria-hidden="true"
                    />
                  )}
                  <div className="min-w-0">
                    <div className="font-semibold">
                      {testResult.ok
                        ? `Connection verified (${Math.round(testResult.latency_ms)} ms)`
                        : `Connection check failed (${Math.round(testResult.latency_ms)} ms)`}
                    </div>
                    <p className="mt-0.5 break-words">{testResult.message}</p>
                  </div>
                </div>
              )}

              {testError && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs text-rose-900"
                >
                  <XCircle
                    className="mt-0.5 h-4 w-4 shrink-0 text-rose-600"
                    aria-hidden="true"
                  />
                  <p className="min-w-0 break-words">{testError}</p>
                </div>
              )}
            </div>
          </section>

          {/* Section 3: Editable System Prompt */}
          <section className="space-y-2.5 border-t border-slate-200 pt-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-500">
                <FileText className="h-3.5 w-3.5" aria-hidden="true" />
                <span>System Prompt</span>
              </div>
              <button
                type="button"
                disabled={isDefaultSystemPrompt}
                onClick={() => {
                  setDraft((prev) => ({
                    ...prev,
                    system_prompt: defaultSystemPrompt,
                  }));
                  setSystemPromptError(null);
                  setSaveError(null);
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 transition hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-teal-600 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <RotateCcw className="h-3 w-3" aria-hidden="true" />
                <span>Reset to Default</span>
              </button>
            </div>

            <div>
              <label
                htmlFor={systemPromptId}
                className="block text-xs font-medium text-slate-700"
              >
                Clinical Assistant Instructions
              </label>
              <p className="mt-0.5 text-[11px] leading-relaxed text-slate-500">
                Sent as the base system prompt to your local model for clinical
                responses. Edit to adjust structure, tone, or specialty focus.
              </p>
              <textarea
                id={systemPromptId}
                rows={5}
                value={draft.system_prompt}
                aria-invalid={systemPromptError ? 'true' : undefined}
                aria-describedby={
                  systemPromptError ? systemPromptErrorId : undefined
                }
                onChange={(event) => {
                  setDraft((prev) => ({
                    ...prev,
                    system_prompt: event.target.value,
                  }));
                  if (systemPromptError && event.target.value.trim().length > 0) {
                    setSystemPromptError(null);
                  }
                  setSaveError(null);
                }}
                placeholder="Enter the clinical system prompt sent to the local model…"
                className={`mt-1.5 w-full min-w-0 resize-y rounded-xl border bg-white px-3 py-2 text-xs leading-relaxed text-slate-900 placeholder:text-slate-400 focus:outline-none focus:ring-2 ${
                  systemPromptError
                    ? 'border-rose-400 focus:border-rose-500 focus:ring-rose-500/20'
                    : 'border-slate-300 focus:border-teal-600 focus:ring-teal-600/15'
                }`}
              />
              {systemPromptError && (
                <p
                  id={systemPromptErrorId}
                  role="alert"
                  className="mt-1 flex items-center gap-1.5 text-xs font-medium text-rose-700"
                >
                  <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>{systemPromptError}</span>
                </p>
              )}
            </div>
          </section>

          {/* Inline validation error on Save */}
          {saveError && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs text-rose-900"
            >
              <AlertCircle
                className="mt-0.5 h-4 w-4 shrink-0 text-rose-600"
                aria-hidden="true"
              />
              <div className="min-w-0">
                <div className="font-semibold">Could not save settings</div>
                <p className="mt-0.5 break-words">{saveError}</p>
              </div>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-end gap-2 border-t border-slate-200 bg-slate-50 px-5 py-3.5">
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-100"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={isSaving}
            className="inline-flex items-center gap-1.5 rounded-xl bg-teal-700 px-4 py-2 text-xs font-semibold text-white shadow-xs transition hover:bg-teal-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-600 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {isSaving && (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            )}
            <span>{isSaving ? 'Saving…' : 'Save Settings'}</span>
          </button>
        </div>
      </form>
    </dialog>
  );
}
