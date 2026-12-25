export type Provider = 'ollama' | 'mock';

export type ChatMode = 'direct' | 'rag' | 'multi_agent' | 'rag_multi_agent';

export interface Settings {
  provider: Provider;
  ollama_url: string;
  model_name: string;
  use_rag: boolean;
  use_multi_agent: boolean;
  top_k: number;
  temperature: number;
  system_prompt: string;
  default_system_prompt: string;
}

export interface SettingsUpdate {
  provider?: Provider;
  ollama_url?: string;
  model_name?: string;
  use_rag?: boolean;
  use_multi_agent?: boolean;
  top_k?: number;
  temperature?: number;
  system_prompt?: string;
}

export interface PendingTurn {
  prompt: string;
  provider: Provider;
  use_rag: boolean;
  use_multi_agent: boolean;
  top_k: number;
}

export interface HealthResponse {
  status: string;
  local_only: boolean;
  provider: Provider;
  ollama_connected: boolean;
  ollama_url: string;
  ollama_error: string | null;
  available_models: string[];
  rag_status: 'placeholder' | 'ready';
  rag_is_placeholder: boolean;
}

export interface TestConnectionRequest {
  provider?: Provider;
  ollama_url?: string;
  model_name?: string;
}

export interface TestConnectionResponse {
  ok: boolean;
  provider: Provider;
  model_name: string;
  latency_ms: number;
  message: string;
}

export interface RetrievedCase {
  case_id: string;
  title: string;
  diagnosis: string;
  snippet: string;
  score: number;
  is_placeholder: boolean;
}

export interface AgentTraceStep {
  agent_name: string;
  role: string;
  output: string;
  latency_ms: number;
}

export interface Message {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  created_at: string;
  mode_used: ChatMode | null;
  model_used: string | null;
  provider_used: Provider | null;
  total_latency_ms: number | null;
  rag_is_placeholder: boolean | null;
  retrieved_cases: RetrievedCase[];
  agent_trace: AgentTraceStep[];
}

export interface SessionSummary {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  message_count: number;
}

export interface SessionDetail {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  messages: Message[];
}

export interface DeleteSessionResponse {
  deleted: boolean;
  id: string;
}

export interface SendMessageRequest {
  content: string;
  use_rag?: boolean;
  use_multi_agent?: boolean;
  top_k?: number;
}

export interface SendMessageResponse {
  session_id: string;
  session_title: string;
  user_message: Message;
  assistant_message: Message;
}

export interface SampleCase {
  id: string;
  label: string;
  tag: string;
  summary: string;
  prompt: string;
}
