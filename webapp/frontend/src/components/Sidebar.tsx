import { useEffect } from 'react';
import {
  MessageSquare,
  Plus,
  ShieldCheck,
  Stethoscope,
  Trash2,
  X,
} from 'lucide-react';
import type { SessionSummary } from '../types';

interface SidebarProps {
  sessions: SessionSummary[];
  activeSessionId: string | null;
  isOpen: boolean;
  isCreating: boolean;
  onClose: () => void;
  onNewChat: () => void;
  onSelectSession: (sessionId: string) => void;
  onDeleteSession: (sessionId: string) => void;
}

function formatSessionTime(isoString: string): string {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return '';
  const now = new Date();
  const sameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate();

  if (sameDay) {
    return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  }
  return date.toLocaleDateString([], { month: 'short', day: 'numeric' });
}

export function Sidebar({
  sessions,
  activeSessionId,
  isOpen,
  isCreating,
  onClose,
  onNewChat,
  onSelectSession,
  onDeleteSession,
}: SidebarProps) {
  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, onClose]);

  const sidebarContent = (
    <div className="flex h-full flex-col bg-slate-900 text-slate-100">
      {/* Brand header */}
      <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3.5">
        <div className="flex min-w-0 items-center gap-2.5">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-teal-600/20 text-teal-400 ring-1 ring-teal-500/30">
            <Stethoscope className="h-4.5 w-4.5" aria-hidden="true" />
          </div>
          <div className="min-w-0">
            <div className="truncate text-sm font-semibold tracking-tight text-white">
              Health Care Agent
            </div>
            <div className="truncate text-[11px] text-slate-400">
              Your Clinical SLM Assistant
            </div>
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close navigation sidebar"
          className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100 lg:hidden"
        >
          <X className="h-4.5 w-4.5" aria-hidden="true" />
        </button>
      </div>

      {/* New Chat button */}
      <div className="p-3">
        <button
          type="button"
          onClick={() => {
            onNewChat();
            onClose();
          }}
          disabled={isCreating}
          className="flex w-full items-center justify-center gap-2 rounded-xl bg-teal-600 px-3.5 py-2.5 text-sm font-medium text-white shadow-xs transition hover:bg-teal-500 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-400 disabled:cursor-not-allowed disabled:opacity-60"
        >
          <Plus className="h-4 w-4" aria-hidden="true" />
          <span>{isCreating ? 'Starting chat…' : 'New Chat'}</span>
        </button>
      </div>

      {/* Session list */}
      <div className="flex-1 overflow-y-auto px-2.5 pb-3">
        <div className="px-2 pb-1.5 pt-1 text-[11px] font-medium uppercase tracking-wider text-slate-400">
          Sessions ({sessions.length})
        </div>
        {sessions.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-800 px-3 py-5 text-center text-xs leading-relaxed text-slate-400">
            No active sessions yet. Start a new chat or select a sample clinical
            case.
          </div>
        ) : (
          <ul className="space-y-1" role="list">
            {sessions.map((session) => {
              const isActive = session.id === activeSessionId;
              const title = session.title.trim() || 'New Consultation';
              const timeLabel = formatSessionTime(session.updated_at);
              return (
                <li key={session.id} className="group relative">
                  <button
                    type="button"
                    onClick={() => {
                      onSelectSession(session.id);
                      onClose();
                    }}
                    aria-current={isActive ? 'page' : undefined}
                    className={`flex w-full items-start gap-2.5 rounded-xl px-2.5 py-2.5 pr-9 text-left transition focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-teal-400 ${
                      isActive
                        ? 'bg-slate-800/95 text-white ring-1 ring-teal-500/40'
                        : 'text-slate-300 hover:bg-slate-800/60 hover:text-white'
                    }`}
                  >
                    <MessageSquare
                      className={`mt-0.5 h-4 w-4 shrink-0 ${
                        isActive ? 'text-teal-400' : 'text-slate-500'
                      }`}
                      aria-hidden="true"
                    />
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-sm font-medium leading-snug">
                        {title}
                      </div>
                      <div className="mt-0.5 flex items-center gap-1.5 text-[11px] text-slate-400">
                        <span>
                          {session.message_count}{' '}
                          {session.message_count === 1 ? 'msg' : 'msgs'}
                        </span>
                        {timeLabel && (
                          <>
                            <span aria-hidden="true">·</span>
                            <span>{timeLabel}</span>
                          </>
                        )}
                      </div>
                    </div>
                  </button>
                  <button
                    type="button"
                    onClick={(event) => {
                      event.stopPropagation();
                      onDeleteSession(session.id);
                    }}
                    aria-label={`Delete chat ${title}`}
                    title="Delete session"
                    className="absolute right-1.5 top-2 rounded-lg p-1.5 text-slate-400 opacity-80 transition hover:bg-rose-500/15 hover:text-rose-300 focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-rose-400 lg:opacity-0 lg:group-hover:opacity-100 lg:group-focus-within:opacity-100"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {/* In-memory local confidentiality notice */}
      <div className="border-t border-slate-800 p-3">
        <div className="rounded-xl bg-slate-800/70 p-3 text-xs leading-relaxed text-slate-300 ring-1 ring-slate-700/60">
          <div className="flex items-center gap-1.5 font-medium text-teal-300">
            <ShieldCheck className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>In-Memory Local Storage</span>
          </div>
          <p className="mt-1 text-[11px] text-slate-400">
            Chats remain strictly on this machine in memory and are cleared
            automatically when the local server restarts.
          </p>
        </div>
      </div>
    </div>
  );

  return (
    <>
      {/* Desktop static sidebar */}
      <aside
        aria-label="Chat sessions"
        className="hidden h-full w-72 shrink-0 border-r border-slate-800 lg:block"
      >
        {sidebarContent}
      </aside>

      {/* Mobile slide-over drawer */}
      {isOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div
            className="fixed inset-0 bg-slate-950/50 backdrop-blur-[1px]"
            onClick={onClose}
            aria-hidden="true"
          />
          <aside
            aria-label="Chat sessions"
            className="relative z-10 flex h-full w-72 max-w-[85vw] flex-col shadow-2xl"
          >
            {sidebarContent}
          </aside>
        </div>
      )}
    </>
  );
}
