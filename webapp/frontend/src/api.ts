import type {
  DeleteSessionResponse,
  HealthResponse,
  SendMessageRequest,
  SendMessageResponse,
  SessionDetail,
  SessionSummary,
  Settings,
  SettingsUpdate,
  TestConnectionRequest,
  TestConnectionResponse,
} from './types';

export function getApiBaseUrl(): string {
  const envBase = import.meta.env.VITE_API_BASE_URL;
  if (typeof envBase === 'string' && envBase.trim().length > 0) {
    return envBase.trim().replace(/\/+$/, '');
  }
  if (
    import.meta.env.DEV ||
    (typeof window !== 'undefined' && window.location.port === '5173')
  ) {
    return 'http://127.0.0.1:8000';
  }
  return '';
}

export const API_BASE_URL = getApiBaseUrl();

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

function extractErrorDetail(payload: unknown, fallback: string): string {
  if (!payload || typeof payload !== 'object') {
    return fallback;
  }

  const record = payload as Record<string, unknown>;
  if (typeof record.detail === 'string' && record.detail.trim().length > 0) {
    return record.detail;
  }

  if (Array.isArray(record.detail)) {
    const messages = record.detail
      .map((item) => {
        if (typeof item === 'string') return item;
        if (item && typeof item === 'object') {
          const entry = item as Record<string, unknown>;
          const msg = typeof entry.msg === 'string' ? entry.msg : '';
          const loc = Array.isArray(entry.loc)
            ? entry.loc.filter((part) => part !== 'body').join('.')
            : '';
          if (loc && msg) return `${loc}: ${msg}`;
          if (msg) return msg;
        }
        return '';
      })
      .filter(Boolean);
    if (messages.length > 0) {
      return messages.join('; ');
    }
  }

  if (typeof record.message === 'string' && record.message.trim().length > 0) {
    return record.message;
  }

  return fallback;
}

async function requestJson<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const url = `${API_BASE_URL}${path}`;
  let response: Response;

  try {
    response = await fetch(url, {
      ...init,
      headers: {
        ...(init.body ? { 'Content-Type': 'application/json' } : {}),
        ...(init.headers ?? {}),
      },
    });
  } catch {
    throw new ApiError(
      0,
      'Cannot reach the local backend server at 127.0.0.1:8000. Verify that the FastAPI server is running locally.',
    );
  }

  const text = await response.text();
  let parsed: unknown = null;
  if (text.length > 0) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = null;
    }
  }

  if (!response.ok) {
    const fallback = `Request failed (HTTP ${response.status})`;
    const detail = extractErrorDetail(parsed, text || fallback);
    throw new ApiError(response.status, detail);
  }

  return parsed as T;
}

export const api = {
  getHealth(): Promise<HealthResponse> {
    return requestJson<HealthResponse>('/api/health');
  },

  getSettings(): Promise<Settings> {
    return requestJson<Settings>('/api/settings');
  },

  updateSettings(patch: SettingsUpdate): Promise<Settings> {
    return requestJson<Settings>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify(patch),
    });
  },

  testConnection(
    payload: TestConnectionRequest,
  ): Promise<TestConnectionResponse> {
    return requestJson<TestConnectionResponse>('/api/settings/test-connection', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  listSessions(): Promise<SessionSummary[]> {
    return requestJson<SessionSummary[]>('/api/sessions');
  },

  createSession(title?: string): Promise<SessionDetail> {
    return requestJson<SessionDetail>('/api/sessions', {
      method: 'POST',
      body: JSON.stringify(title ? { title } : {}),
    });
  },

  getSession(sessionId: string): Promise<SessionDetail> {
    return requestJson<SessionDetail>(
      `/api/sessions/${encodeURIComponent(sessionId)}`,
    );
  },

  deleteSession(sessionId: string): Promise<DeleteSessionResponse> {
    return requestJson<DeleteSessionResponse>(
      `/api/sessions/${encodeURIComponent(sessionId)}`,
      { method: 'DELETE' },
    );
  },

  sendMessage(
    sessionId: string,
    payload: SendMessageRequest,
  ): Promise<SendMessageResponse> {
    return requestJson<SendMessageResponse>(
      `/api/sessions/${encodeURIComponent(sessionId)}/messages`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
    );
  },
};
