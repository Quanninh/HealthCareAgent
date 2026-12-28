import {
  BookOpen,
  Cpu,
  GitBranch,
  Menu,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
} from 'lucide-react';
import type { HealthResponse, Settings } from '../types';

interface TopBarProps {
  settings: Settings;
  health: HealthResponse | null;
  backendOnline: boolean;
  isRefreshingHealth: boolean;
  onOpenSidebar: () => void;
  onRefreshHealth: () => void;
  onOpenSettings: () => void;
}

export function TopBar({
  settings,
  health,
  backendOnline,
  isRefreshingHealth,
  onOpenSidebar,
  onRefreshHealth,
  onOpenSettings,
}: TopBarProps) {
  const isMock = settings.provider === 'mock';
  const ollamaConnected = Boolean(health?.ollama_connected);
  const ragIsPlaceholder = health ? health.rag_is_placeholder : true;

  let statusDotClass = 'bg-amber-500';
  let statusText = 'Ollama Offline';
  let statusPillClass =
    'border-amber-200 bg-amber-50 text-amber-800 hover:bg-amber-100';

  if (!backendOnline) {
    statusDotClass = 'bg-rose-500';
    statusText = 'Backend Offline';
    statusPillClass =
      'border-rose-200 bg-rose-50 text-rose-800 hover:bg-rose-100';
  } else if (isMock) {
    statusDotClass = 'bg-indigo-500';
    statusText = 'Mock Mode';
    statusPillClass =
      'border-indigo-200 bg-indigo-50 text-indigo-800 hover:bg-indigo-100';
  } else if (ollamaConnected) {
    statusDotClass = 'bg-emerald-500';
    statusText = 'Ollama Ready';
    statusPillClass =
      'border-emerald-200 bg-emerald-50 text-emerald-800 hover:bg-emerald-100';
  }

  return (
    <header className="sticky top-0 z-20 flex min-h-14 w-full shrink-0 items-center justify-between gap-2 border-b border-slate-200 bg-white/95 px-3 py-2 backdrop-blur-xs sm:px-4">
      {/* Left: Mobile menu + Title + Local Only badge */}
      <div className="flex min-w-0 items-center gap-2 sm:gap-3">
        <button
          type="button"
          onClick={onOpenSidebar}
          aria-label="Open chat sessions"
          className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-600 transition hover:bg-slate-50 hover:text-slate-900 lg:hidden"
        >
          <Menu className="h-4.5 w-4.5" aria-hidden="true" />
        </button>

        <div className="flex min-w-0 items-center gap-2">
          <div className="min-w-0">
            <h1 className="truncate text-sm font-semibold tracking-tight text-slate-900 sm:text-base">
              Health Care Agent
            </h1>
            <p className="hidden truncate text-[11px] text-slate-500 sm:block">
              Your Clinical SLM Assistant
            </p>
          </div>

          <span
            className="inline-flex shrink-0 items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-800"
            title="All requests stay on 127.0.0.1 / localhost with zero external network calls"
          >
            <ShieldCheck className="h-3 w-3 shrink-0" aria-hidden="true" />
            <span>Privacy is our top priority</span>
          </span>
        </div>
      </div>

      {/* Right: Active mode pills + Connection Status + Settings */}
      <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
        {/* Active mode indicators (desktop / tablet) */}
        <div className="hidden items-center gap-1.5 xl:flex">
          <span
            className="inline-flex max-w-[165px] items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-700"
            title={`Active model: ${settings.model_name}`}
          >
            <Cpu className="h-3.5 w-3.5 shrink-0 text-slate-500" aria-hidden="true" />
            <span className="truncate">{settings.model_name}</span>
          </span>

          {settings.use_rag && (
            <span
              className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium ${
                ragIsPlaceholder
                  ? 'border-amber-200 bg-amber-50 text-amber-800'
                  : 'border-teal-200 bg-teal-50 text-teal-800'
              }`}
              title={
                ragIsPlaceholder
                  ? 'RAG enabled using Placeholder KB until final clinical knowledge base is connected'
                  : 'RAG enabled'
              }
            >
              <BookOpen className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>RAG</span>
              {ragIsPlaceholder && (
                <span className="rounded bg-amber-200/70 px-1 py-0 text-[10px] font-semibold uppercase tracking-wide text-amber-900">
                  Stub
                </span>
              )}
            </span>
          )}

          {settings.use_multi_agent && (
            <span
              className="inline-flex items-center gap-1 rounded-full border border-teal-200 bg-teal-50 px-2.5 py-1 text-xs font-medium text-teal-800"
              title="3-step Multi-Agent pipeline: Intake → Diagnostician → Verifier"
            >
              <GitBranch className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>Multi-Agent</span>
            </span>
          )}
        </div>

        {/* Live connection status pill + quick refresh */}
        <div className="flex items-center">
          <button
            type="button"
            onClick={onOpenSettings}
            title={
              health?.ollama_error
                ? `${statusText}: ${health.ollama_error}`
                : `${statusText} — click to configure`
            }
            className={`inline-flex h-8 items-center gap-1.5 rounded-l-lg border px-2.5 text-xs font-medium transition ${statusPillClass}`}
          >
            <span
              className={`h-2 w-2 shrink-0 rounded-full ${statusDotClass}`}
              aria-hidden="true"
            />
            <span className="hidden sm:inline">{statusText}</span>
            <span className="sm:hidden">
              {!backendOnline
                ? 'Offline'
                : isMock
                  ? 'Mock'
                  : ollamaConnected
                    ? 'Ready'
                    : 'Offline'}
            </span>
          </button>
          <button
            type="button"
            onClick={onRefreshHealth}
            disabled={isRefreshingHealth}
            aria-label="Refresh local runtime status"
            title="Refresh local runtime status"
            className="inline-flex h-8 w-8 items-center justify-center rounded-r-lg border border-l-0 border-slate-200 bg-white text-slate-500 transition hover:bg-slate-50 hover:text-slate-800 disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${isRefreshingHealth ? 'animate-spin' : ''}`}
              aria-hidden="true"
            />
          </button>
        </div>

        {/* Settings button */}
        <button
          type="button"
          onClick={onOpenSettings}
          className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-medium text-slate-700 shadow-2xs transition hover:bg-slate-50 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-600"
        >
          <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
          <span className="hidden sm:inline">Settings</span>
        </button>
      </div>
    </header>
  );
}
