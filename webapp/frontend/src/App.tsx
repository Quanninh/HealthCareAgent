import { useCallback, useEffect, useRef, useState } from 'react';
import { api, ApiError } from './api';
import { ChatWindow } from './components/ChatWindow';
import { SettingsModal } from './components/SettingsModal';
import { Sidebar } from './components/Sidebar';
import { TopBar } from './components/TopBar';
import type {
  HealthResponse,
  Message,
  PendingTurn,
  SessionDetail,
  SessionSummary,
  Settings,
  SettingsUpdate,
} from './types';

const DRAFT_SESSION_KEY = '__draft__';

// Mirrors DEFAULT_SYSTEM_PROMPT in webapp/backend/schemas.py for pre-bootstrap/offline fallback
const FALLBACK_SYSTEM_PROMPT =
  'You are a local-only clinical diagnosis decision-support assistant. Provide structured, evidence-minded clinical reasoning including: Primary Working Impression, Differential Diagnoses, Suggested Diagnostic Workup, and Red Flags to monitor. Never fabricate clinical findings and remind the user that outputs support—not replace—licensed clinical judgment.';

const DEFAULT_SETTINGS: Settings = {
  provider: 'ollama',
  ollama_url: 'http://127.0.0.1:11434',
  model_name: 'llama3.2:3b',
  use_rag: false,
  use_multi_agent: false,
  top_k: 3,
  temperature: 0.2,
  system_prompt: FALLBACK_SYSTEM_PROMPT,
  default_system_prompt: FALLBACK_SYSTEM_PROMPT,
};

function normalizeSettings(raw: Settings): Settings {
  const defaultPrompt =
    typeof raw.default_system_prompt === 'string' &&
    raw.default_system_prompt.trim().length > 0
      ? raw.default_system_prompt
      : FALLBACK_SYSTEM_PROMPT;
  const currentPrompt =
    typeof raw.system_prompt === 'string' && raw.system_prompt.trim().length > 0
      ? raw.system_prompt
      : defaultPrompt;
  return {
    ...raw,
    system_prompt: currentPrompt,
    default_system_prompt: defaultPrompt,
  };
}

function mergeMessages(existing: Message[], incoming: Message[]): Message[] {
  const seen = new Set(existing.map((m) => m.id));
  const merged = [...existing];
  for (const msg of incoming) {
    if (!seen.has(msg.id)) {
      seen.add(msg.id);
      merged.push(msg);
    }
  }
  return merged;
}

export default function App() {
  const [settings, setSettings] = useState<Settings>(DEFAULT_SETTINGS);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [backendOnline, setBackendOnline] = useState<boolean>(true);
  const [isRefreshingHealth, setIsRefreshingHealth] = useState<boolean>(false);

  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [sessionDetailsById, setSessionDetailsById] = useState<
    Record<string, SessionDetail>
  >({});
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);

  // Strict per-session state maps so pending prompts, spinners, and errors never leak across chats
  const [pendingBySession, setPendingBySession] = useState<
    Record<string, PendingTurn>
  >({});
  const [errorBySession, setErrorBySession] = useState<Record<string, string>>(
    {},
  );
  const [globalError, setGlobalError] = useState<string | null>(null);

  const [isSidebarOpen, setIsSidebarOpen] = useState<boolean>(false);
  const [isSettingsOpen, setIsSettingsOpen] = useState<boolean>(false);
  const [isCreatingSession, setIsCreatingSession] = useState<boolean>(false);
  const [isUpdatingToggle, setIsUpdatingToggle] = useState<boolean>(false);

  // Refs for race-safe async callbacks
  const activeSessionIdRef = useRef<string | null>(null);
  const deletedSessionIdsRef = useRef<Set<string>>(new Set());

  const selectActiveSessionId = useCallback((nextId: string | null) => {
    activeSessionIdRef.current = nextId;
    setActiveSessionId(nextId);
  }, []);

  const refreshHealth = useCallback(async () => {
    setIsRefreshingHealth(true);
    try {
      const data = await api.getHealth();
      setHealth(data);
      setBackendOnline(true);
      try {
        const latestSettings = await api.getSettings();
        setSettings(normalizeSettings(latestSettings));
      } catch {
        // Keep current settings if settings refresh fails transiently
      }
    } catch {
      setBackendOnline(false);
    } finally {
      setIsRefreshingHealth(false);
    }
  }, []);

  const refreshSessions = useCallback(async () => {
    const list = await api.listSessions();
    const filtered = list.filter(
      (item) => !deletedSessionIdsRef.current.has(item.id),
    );
    setSessions(filtered);
    return filtered;
  }, []);

  // Initial bootstrap: await health before settings so post-health model discovery
  // is reflected immediately, while loading sessions in parallel.
  useEffect(() => {
    let active = true;
    const bootstrap = async () => {
      setIsRefreshingHealth(true);
      const sessionsPromise = api.listSessions();
      const healthAndSettingsPromise = (async () => {
        let healthData: HealthResponse | null = null;
        let healthOk = false;
        try {
          healthData = await api.getHealth();
          healthOk = true;
        } catch {
          healthOk = false;
        }

        let settingsData: Settings | null = null;
        let settingsOk = false;
        try {
          settingsData = await api.getSettings();
          settingsOk = true;
        } catch {
          settingsOk = false;
        }

        return { healthData, healthOk, settingsData, settingsOk };
      })();

      const [hsResult, sessionsRes] = await Promise.allSettled([
        healthAndSettingsPromise,
        sessionsPromise,
      ]);

      if (!active) return;

      const hs = hsResult.status === 'fulfilled' ? hsResult.value : null;
      const anySuccess =
        Boolean(hs?.healthOk) ||
        Boolean(hs?.settingsOk) ||
        sessionsRes.status === 'fulfilled';
      setBackendOnline(anySuccess);

      if (hs?.healthOk && hs.healthData) {
        setHealth(hs.healthData);
      }
      if (hs?.settingsOk && hs.settingsData) {
        setSettings(normalizeSettings(hs.settingsData));
      }
      if (sessionsRes.status === 'fulfilled') {
        const list = sessionsRes.value;
        setSessions(list);
        if (list.length > 0) {
          const firstId = list[0].id;
          selectActiveSessionId(firstId);
          try {
            const detail = await api.getSession(firstId);
            if (active && !deletedSessionIdsRef.current.has(firstId)) {
              setSessionDetailsById((prev) => ({
                ...prev,
                [firstId]: detail,
              }));
            }
          } catch {
            // Keep clean view if session vanished
          }
        }
      }

      setIsRefreshingHealth(false);
    };

    void bootstrap();
    return () => {
      active = false;
    };
  }, [selectActiveSessionId]);

  const handleNewChat = useCallback(async () => {
    setIsCreatingSession(true);
    setGlobalError(null);
    try {
      const created = await api.createSession();
      setSessionDetailsById((prev) => ({ ...prev, [created.id]: created }));
      selectActiveSessionId(created.id);
      setSessions((prev) => [
        {
          id: created.id,
          title: created.title,
          created_at: created.created_at,
          updated_at: created.updated_at,
          message_count: created.messages.length,
        },
        ...prev.filter((item) => item.id !== created.id),
      ]);
      setBackendOnline(true);
    } catch (error) {
      const msg =
        error instanceof ApiError
          ? error.detail
          : 'Failed to create a new local chat session.';
      setGlobalError(msg);
      if (error instanceof ApiError && error.status === 0) {
        setBackendOnline(false);
      }
    } finally {
      setIsCreatingSession(false);
    }
  }, [selectActiveSessionId]);

  const handleSelectSession = useCallback(
    async (sessionId: string) => {
      selectActiveSessionId(sessionId);
      setGlobalError(null);
      try {
        const detail = await api.getSession(sessionId);
        if (deletedSessionIdsRef.current.has(sessionId)) return;
        setSessionDetailsById((prev) => ({ ...prev, [sessionId]: detail }));
        setBackendOnline(true);
      } catch (error) {
        if (deletedSessionIdsRef.current.has(sessionId)) return;
        const msg =
          error instanceof ApiError
            ? error.detail
            : 'Could not load the selected chat session.';
        setErrorBySession((prev) => ({ ...prev, [sessionId]: msg }));
      }
    },
    [selectActiveSessionId],
  );

  const handleDeleteSession = useCallback(
    async (sessionId: string) => {
      setGlobalError(null);
      // Mark deleted immediately so any in-flight sendMessage / getSession for this ID is ignored
      deletedSessionIdsRef.current.add(sessionId);

      // Clean up local per-session state immediately
      setPendingBySession((prev) => {
        if (!(sessionId in prev)) return prev;
        const next = { ...prev };
        delete next[sessionId];
        return next;
      });
      setErrorBySession((prev) => {
        if (!(sessionId in prev)) return prev;
        const next = { ...prev };
        delete next[sessionId];
        return next;
      });
      setSessionDetailsById((prev) => {
        if (!(sessionId in prev)) return prev;
        const next = { ...prev };
        delete next[sessionId];
        return next;
      });

      try {
        await api.deleteSession(sessionId);
        setSessions((prev) => {
          const remaining = prev.filter((item) => item.id !== sessionId);
          if (activeSessionIdRef.current === sessionId) {
            if (remaining.length > 0) {
              const nextId = remaining[0].id;
              selectActiveSessionId(nextId);
              void api
                .getSession(nextId)
                .then((detail) => {
                  if (!deletedSessionIdsRef.current.has(nextId)) {
                    setSessionDetailsById((curr) => ({
                      ...curr,
                      [nextId]: detail,
                    }));
                  }
                })
                .catch(() => {});
            } else {
              selectActiveSessionId(null);
            }
          }
          return remaining;
        });
      } catch (error) {
        deletedSessionIdsRef.current.delete(sessionId);
        const msg =
          error instanceof ApiError
            ? error.detail
            : 'Could not delete chat session.';
        setGlobalError(msg);
      }
    },
    [selectActiveSessionId],
  );

  const handleSaveSettings = useCallback(
    async (patch: SettingsUpdate) => {
      const updated = await api.updateSettings(patch);
      setSettings(normalizeSettings(updated));
      setBackendOnline(true);
      await refreshHealth();
    },
    [refreshHealth],
  );

  const handleToggleRag = useCallback(async () => {
    const nextValue = !settings.use_rag;
    setIsUpdatingToggle(true);
    setSettings((prev) => ({ ...prev, use_rag: nextValue }));
    try {
      const updated = await api.updateSettings({ use_rag: nextValue });
      setSettings(normalizeSettings(updated));
      setBackendOnline(true);
    } catch (error) {
      setSettings((prev) => ({ ...prev, use_rag: !nextValue }));
      const msg =
        error instanceof ApiError
          ? error.detail
          : 'Could not update RAG setting.';
      setGlobalError(msg);
    } finally {
      setIsUpdatingToggle(false);
    }
  }, [settings.use_rag]);

  const handleToggleMultiAgent = useCallback(async () => {
    const nextValue = !settings.use_multi_agent;
    setIsUpdatingToggle(true);
    setSettings((prev) => ({ ...prev, use_multi_agent: nextValue }));
    try {
      const updated = await api.updateSettings({ use_multi_agent: nextValue });
      setSettings(normalizeSettings(updated));
      setBackendOnline(true);
    } catch (error) {
      setSettings((prev) => ({ ...prev, use_multi_agent: !nextValue }));
      const msg =
        error instanceof ApiError
          ? error.detail
          : 'Could not update Multi-Agent setting.';
      setGlobalError(msg);
    } finally {
      setIsUpdatingToggle(false);
    }
  }, [settings.use_multi_agent]);

  const handleSwitchToMock = useCallback(async () => {
    const currentKey = activeSessionIdRef.current ?? DRAFT_SESSION_KEY;
    setGlobalError(null);
    setErrorBySession((prev) => {
      if (!(currentKey in prev)) return prev;
      const next = { ...prev };
      delete next[currentKey];
      return next;
    });
    try {
      const updated = await api.updateSettings({ provider: 'mock' });
      setSettings(normalizeSettings(updated));
      setBackendOnline(true);
      await refreshHealth();
    } catch (error) {
      const msg =
        error instanceof ApiError
          ? error.detail
          : 'Could not switch to Mock provider.';
      setGlobalError(msg);
    }
  }, [refreshHealth]);

  const handleDismissError = useCallback(() => {
    const currentKey = activeSessionIdRef.current ?? DRAFT_SESSION_KEY;
    setGlobalError(null);
    setErrorBySession((prev) => {
      if (!(currentKey in prev)) return prev;
      const next = { ...prev };
      delete next[currentKey];
      return next;
    });
  }, []);

  const handleSendMessage = useCallback(
    async (content: string) => {
      const initialSessionId = activeSessionIdRef.current;
      let boundKey = initialSessionId ?? DRAFT_SESSION_KEY;

      const pendingTurn: PendingTurn = {
        prompt: content,
        provider: settings.provider,
        use_rag: settings.use_rag,
        use_multi_agent: settings.use_multi_agent,
        top_k: settings.top_k,
      };

      setGlobalError(null);
      setErrorBySession((prev) => {
        if (!(boundKey in prev)) return prev;
        const next = { ...prev };
        delete next[boundKey];
        return next;
      });
      setPendingBySession((prev) => ({ ...prev, [boundKey]: pendingTurn }));

      try {
        let targetSessionId = initialSessionId;

        if (!targetSessionId) {
          const created = await api.createSession();
          targetSessionId = created.id;
          boundKey = created.id;

          setSessionDetailsById((prev) => ({ ...prev, [created.id]: created }));
          setSessions((prev) => [
            {
              id: created.id,
              title: created.title,
              created_at: created.created_at,
              updated_at: created.updated_at,
              message_count: created.messages.length,
            },
            ...prev.filter((item) => item.id !== created.id),
          ]);

          // Atomically move pending turn from draft sentinel to the newly created session ID
          setPendingBySession((prev) => {
            const next = { ...prev };
            delete next[DRAFT_SESSION_KEY];
            next[created.id] = pendingTurn;
            return next;
          });

          // Only focus the newly created session if the user is still on the blank New Chat screen
          if (activeSessionIdRef.current === null) {
            selectActiveSessionId(created.id);
          }
        }

        const response = await api.sendMessage(targetSessionId, {
          content,
          use_rag: pendingTurn.use_rag,
          use_multi_agent: pendingTurn.use_multi_agent,
          top_k: pendingTurn.top_k,
        });

        // If the user deleted this session while the request was in-flight, discard the late response
        if (deletedSessionIdsRef.current.has(targetSessionId)) {
          return;
        }

        const nowIso = response.assistant_message.created_at;

        setSessionDetailsById((prev) => {
          const existing = prev[targetSessionId];
          const mergedMessages = mergeMessages(existing?.messages ?? [], [
            response.user_message,
            response.assistant_message,
          ]);
          return {
            ...prev,
            [targetSessionId]: {
              id: response.session_id,
              title: response.session_title,
              created_at: existing?.created_at ?? nowIso,
              updated_at: nowIso,
              messages: mergedMessages,
            },
          };
        });

        setBackendOnline(true);

        setSessions((prev) => {
          const existingSummary = prev.find((item) => item.id === targetSessionId);
          const nextCount = (existingSummary?.message_count ?? 0) + 2;
          const summary: SessionSummary = {
            id: response.session_id,
            title: response.session_title,
            created_at: existingSummary?.created_at ?? nowIso,
            updated_at: nowIso,
            message_count: nextCount,
          };
          return [summary, ...prev.filter((item) => item.id !== summary.id)];
        });

        // Sync authoritative session summaries in background without disturbing activeSessionId
        void refreshSessions().catch(() => {});
      } catch (error) {
        if (boundKey !== DRAFT_SESSION_KEY && deletedSessionIdsRef.current.has(boundKey)) {
          return;
        }
        const msg =
          error instanceof ApiError
            ? error.detail
            : 'Unexpected error while generating a local response.';
        setErrorBySession((prev) => ({ ...prev, [boundKey]: msg }));
        if (error instanceof ApiError && error.status === 0) {
          setBackendOnline(false);
        }
        void refreshHealth();
      } finally {
        setPendingBySession((prev) => {
          if (!(boundKey in prev)) return prev;
          const next = { ...prev };
          delete next[boundKey];
          return next;
        });
      }
    },
    [
      refreshHealth,
      refreshSessions,
      selectActiveSessionId,
      settings.provider,
      settings.top_k,
      settings.use_multi_agent,
      settings.use_rag,
    ],
  );

  const activeSessionKey = activeSessionId ?? DRAFT_SESSION_KEY;
  const activeSession = activeSessionId
    ? sessionDetailsById[activeSessionId] ?? null
    : null;
  const activePendingTurn = pendingBySession[activeSessionKey] ?? null;
  const activeErrorMessage = errorBySession[activeSessionKey] ?? globalError;

  return (
    <div className="flex h-dvh w-full overflow-hidden bg-slate-50 text-slate-900">
      <Sidebar
        sessions={sessions}
        activeSessionId={activeSessionId}
        isOpen={isSidebarOpen}
        isCreating={isCreatingSession}
        onClose={() => setIsSidebarOpen(false)}
        onNewChat={() => void handleNewChat()}
        onSelectSession={(id) => void handleSelectSession(id)}
        onDeleteSession={(id) => void handleDeleteSession(id)}
      />

      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <TopBar
          settings={settings}
          health={health}
          backendOnline={backendOnline}
          isRefreshingHealth={isRefreshingHealth}
          onOpenSidebar={() => setIsSidebarOpen(true)}
          onRefreshHealth={() => void refreshHealth()}
          onOpenSettings={() => setIsSettingsOpen(true)}
        />

        <main className="flex min-h-0 flex-1 flex-col overflow-hidden">
          <ChatWindow
            session={activeSession}
            settings={settings}
            health={health}
            backendOnline={backendOnline}
            pendingTurn={activePendingTurn}
            isUpdatingToggle={isUpdatingToggle}
            errorMessage={activeErrorMessage}
            onSendMessage={(text) => void handleSendMessage(text)}
            onToggleRag={() => void handleToggleRag()}
            onToggleMultiAgent={() => void handleToggleMultiAgent()}
            onOpenSettings={() => setIsSettingsOpen(true)}
            onSwitchToMock={() => void handleSwitchToMock()}
            onDismissError={handleDismissError}
          />
        </main>
      </div>

      <SettingsModal
        isOpen={isSettingsOpen}
        settings={settings}
        health={health}
        isRefreshingHealth={isRefreshingHealth}
        onClose={() => setIsSettingsOpen(false)}
        onSave={handleSaveSettings}
        onRefreshHealth={refreshHealth}
      />
    </div>
  );
}
