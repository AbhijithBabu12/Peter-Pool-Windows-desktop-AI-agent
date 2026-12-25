export interface HealthResponse {
  status: string;
  paused?: boolean;
  model: string;
  llm_url: string;
  backend: string;
  db_path: string;
  scheduler_enabled?: boolean;
  model_mode?: 'hybrid' | 'local_only';
  active_provider?: string;
  smart_model?: string;
}

export interface ModelConfigStatus {
  mode: 'hybrid' | 'local_only';
  provider?: string;
  local_url: string;
  local_model: string;
  smart_enabled: boolean;
  smart_url: string;
  smart_model: string;
  presets?: Record<string, { url: string; model: string }>;
}

export type AgentStreamEvent =
  | { type: 'stage'; agent: string; message: string }
  | { type: 'step'; step: StepResult }
  | { type: 'done'; result: AgentRunResponse }
  | { type: 'error'; error: string };

export interface LlmHealthResponse {
  reachable: boolean;
  url: string;
  status_code?: number;
  error?: string;
}

export interface StepResult {
  tool: string;
  arguments: Record<string, unknown>;
  status: 'success' | 'blocked' | 'error';
  output: Record<string, unknown>;
}

export interface MemoryItem {
  id: number;
  category: string;
  key: string;
  value: string;
  created_at: string;
  updated_at: string;
}

export interface AgentRunResponse {
  conversation_id: number;
  task_id: number | null;
  intent: string;
  model_mode?: string;
  model_used?: string;
  actions: Array<{ tool: string; arguments: Record<string, unknown> }>;
  steps: StepResult[];
  saved_memory: MemoryItem | null;
  reply: string;
}

export interface ConversationSummary {
  id: number;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface ConversationMessage {
  id: number;
  conversation_id: number;
  role: 'system' | 'user' | 'assistant';
  content: string;
  created_at: string;
}

export interface TaskItem {
  id: number;
  conversation_id: number | null;
  title: string;
  status: 'pending' | 'running' | 'completed' | 'failed';
  result_summary: string;
  created_at: string;
  updated_at: string;
}

export interface ReminderItem {
  id: number;
  title: string;
  remind_at: string;
  status: 'pending' | 'triggered' | 'cancelled';
  created_at: string;
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    ...init,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const err = (await res.json()) as { detail?: string };
      if (err.detail) detail = err.detail;
    } catch {
      // ignore non-JSON error body
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const api = {
  getHealth: () => requestJson<HealthResponse>('/health'),
  getLlmHealth: () => requestJson<LlmHealthResponse>('/health/llm'),
  getModelConfig: () => requestJson<ModelConfigStatus>('/config/models'),
  getAvailableModels: () => requestJson<Record<string, string[]>>('/config/models/available'),
  updateLlmConfig: (payload: {
    url?: string;
    provider?: string;
    smart_url?: string;
    smart_model?: string;
    smart_api_key?: string;
  }) =>
    requestJson<{ llm_url: string; models: ModelConfigStatus; health: LlmHealthResponse }>(
      '/config/llm',
      {
        method: 'POST',
        body: JSON.stringify(payload),
      },
    ),
  pauseAgent: () => requestJson<{ paused: boolean }>('/agent/pause', { method: 'POST' }),
  resumeAgent: () => requestJson<{ paused: boolean }>('/agent/resume', { method: 'POST' }),
  runAgent: (message: string, conversationId: number | null) =>
    requestJson<AgentRunResponse>('/agent/run', {
      method: 'POST',
      body: JSON.stringify({ message, conversation_id: conversationId }),
    }),
  runAgentStream: async (
    message: string,
    conversationId: number | null,
    onEvent: (event: AgentStreamEvent) => void,
    signal?: AbortSignal,
  ): Promise<AgentRunResponse> => {
    const res = await fetch('/agent/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message, conversation_id: conversationId }),
      signal,
    });
    if (!res.ok || !res.body) {
      throw new Error(`HTTP ${res.status}`);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let finalResult: AgentRunResponse | null = null;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split('\n\n');
      buffer = blocks.pop() ?? '';
      for (const block of blocks) {
        for (const line of block.split('\n')) {
          if (!line.startsWith('data: ')) continue;
          const evt = JSON.parse(line.slice(6)) as AgentStreamEvent;
          onEvent(evt);
          if (evt.type === 'error') {
            throw new Error(evt.error);
          }
          if (evt.type === 'done') {
            finalResult = evt.result;
          }
        }
      }
    }
    if (!finalResult) {
      throw new Error('Stream ended without a final agent result.');
    }
    return finalResult;
  },
  listConversations: () =>
    requestJson<{ conversations: ConversationSummary[] }>('/conversations?limit=20'),
  getMessages: (conversationId: number) =>
    requestJson<{ messages: ConversationMessage[] }>(`/conversations/${conversationId}/messages`),
  listMemories: () => requestJson<{ memories: MemoryItem[] }>('/memories'),
  saveMemory: (category: string, key: string, value: string) =>
    requestJson<{ memory: MemoryItem }>('/memories', {
      method: 'POST',
      body: JSON.stringify({ category, key, value }),
    }),
  deleteMemory: (id: number) =>
    requestJson<{ deleted: boolean }>(`/memories/${id}`, { method: 'DELETE' }),
  listTasks: () => requestJson<{ tasks: TaskItem[] }>('/tasks?limit=20'),
  listReminders: () => requestJson<{ reminders: ReminderItem[] }>('/reminders'),
  createReminder: (title: string, remindAt: string) =>
    requestJson<{ reminder: ReminderItem }>('/reminders', {
      method: 'POST',
      body: JSON.stringify({ title, remind_at: remindAt }),
    }),
  cancelReminder: (id: number) =>
    requestJson<{ id: number; cancelled: boolean }>(`/reminders/${id}`, { method: 'DELETE' }),
};
