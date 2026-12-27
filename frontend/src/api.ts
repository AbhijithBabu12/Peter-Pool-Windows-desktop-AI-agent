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
  | { type: 'token'; delta: string; model_used?: string }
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

export interface ImageAnalyzeResponse {
  conversation_id: number;
  filename: string;
  reply: string;
  model_used: string;
  width: number;
  height: number;
  prompt?: string;
}

export interface FileAnalyzeResponse {
  conversation_id: number;
  filename: string;
  size_bytes: number;
  truncated?: boolean;
  intent?: string;
  reply: string;
  model_used: string;
}

export interface ReminderItem {
  id: number;
  title: string;
  remind_at: string;
  status: 'pending' | 'triggered' | 'cancelled';
  created_at: string;
}

export interface ReminderNotification {
  id: number;
  seq: number;
  title: string;
  remind_at: string;
  triggered_at: string;
  status: string;
  notification?: { delivered?: boolean; toast_enabled?: boolean; error?: string };
}

export interface AppAlert {
  id: number;
  seq?: number;
  source: string;
  external_id: string;
  sender: string;
  title: string;
  body: string;
  priority: 'high' | 'normal' | 'low';
  status: 'unread' | 'read' | 'dismissed';
  triggered_at: string;
}

export interface AlertRule {
  id: number;
  source: string;
  rule_type: 'vip' | 'mute' | 'keyword';
  pattern: string;
  enabled: boolean;
  created_at: string;
}

export interface AlertWatcherStatus {
  paused: boolean;
  unread_count: number;
  whatsapp: {
    enabled: boolean;
    app_running: boolean;
    app_visible?: boolean;
    last_error: string;
  };
  gmail: {
    enabled: boolean;
    primary_only?: boolean;
    mode: 'oauth' | 'imap' | 'unconfigured';
    configured: boolean;
    gmail_email: string;
    gmail_password_set: boolean;
    oauth_credentials_present: boolean;
    oauth_token_present: boolean;
    last_error: string;
  };
  win_toast: {
    enabled: boolean;
    os_notifications_enabled?: boolean;
    last_error: string;
  };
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
  listDueNotifications: (since: number) =>
    requestJson<{ latest_seq: number; notifications: ReminderNotification[] }>(
      `/reminders/notifications?since=${since}`,
    ),
  createReminder: (title: string, remindAt: string) =>
    requestJson<{ reminder: ReminderItem }>('/reminders', {
      method: 'POST',
      body: JSON.stringify({ title, remind_at: remindAt }),
    }),
  cancelReminder: (id: number) =>
    requestJson<{ id: number; cancelled: boolean }>(`/reminders/${id}`, { method: 'DELETE' }),
  listAlerts: (source?: string, status = 'active') => {
    const params = new URLSearchParams();
    if (source && source !== 'all') params.set('source', source);
    if (status && status !== 'all') params.set('status', status);
    const qs = params.toString();
    return requestJson<{ alerts: AppAlert[]; unread_count: number }>(
      qs ? `/alerts?${qs}` : '/alerts',
    );
  },
  listAlertNotifications: (since: number) =>
    requestJson<{ latest_seq: number; notifications: AppAlert[] }>(
      `/alerts/notifications?since=${since}`,
    ),
  markAlertRead: (id: number) =>
    requestJson<{ id: number; unread_count: number }>(`/alerts/${id}/read`, { method: 'POST' }),
  dismissAlert: (id: number) =>
    requestJson<{ id: number; unread_count: number }>(`/alerts/${id}/dismiss`, { method: 'POST' }),
  markAllAlertsRead: (source?: string) =>
    requestJson<{ marked_read: number; unread_count: number }>(
      source && source !== 'all' ? `/alerts/read-all?source=${encodeURIComponent(source)}` : '/alerts/read-all',
      { method: 'POST' },
    ),
  listAlertRules: () => requestJson<{ rules: AlertRule[] }>('/alerts/rules'),
  addAlertRule: (source: string, ruleType: 'vip' | 'mute' | 'keyword', pattern: string) =>
    requestJson<{ rule: AlertRule }>('/alerts/rules', {
      method: 'POST',
      body: JSON.stringify({ source, rule_type: ruleType, pattern }),
    }),
  deleteAlertRule: (id: number) =>
    requestJson<{ deleted: boolean }>(`/alerts/rules/${id}`, { method: 'DELETE' }),
  getAlertWatchers: () => requestJson<AlertWatcherStatus>('/alerts/watchers'),
  updateAlertWatchers: (payload: {
    whatsapp_enabled?: boolean;
    gmail_enabled?: boolean;
    gmail_primary_only?: boolean;
    win_toast_enabled?: boolean;
    gmail_email?: string;
    gmail_app_password?: string;
  }) =>
    requestJson<AlertWatcherStatus>('/alerts/watchers/config', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  checkAlertsNow: () =>
    requestJson<{ new_alerts: AppAlert[]; status: AlertWatcherStatus }>('/alerts/watchers/check', {
      method: 'POST',
    }),
  sendTestAlert: (source: 'whatsapp' | 'gmail') =>
    requestJson<{ alert: AppAlert; unread_count: number }>('/alerts/test', {
      method: 'POST',
      body: JSON.stringify(
        source === 'whatsapp'
          ? { source: 'whatsapp', sender: 'Mom', title: 'Call me when you are free' }
          : { source: 'gmail', sender: 'GitHub', title: 'Security alert: new sign-in' },
      ),
    }),
  listVoicePresets: () =>
    requestJson<{
      voices: Array<{ id: string; label: string; style: string }>;
      default_voice: string;
    }>('/voice/voices'),
  analyzeImage: async (
    image: File,
    prompt = '',
    mode: 'auto' | 'ocr' | 'vision' = 'auto',
    conversationId: number | null = null,
    signal?: AbortSignal,
  ): Promise<ImageAnalyzeResponse> => {
    const form = new FormData();
    form.append('image', image);
    form.append('prompt', prompt);
    form.append('mode', mode);
    if (conversationId !== null) {
      form.append('conversation_id', String(conversationId));
    }
    const resp = await fetch('/vision/analyze', {
      method: 'POST',
      body: form,
      signal,
    });
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const data = await resp.json();
        detail = data.detail || detail;
      } catch {
        // ignore parse failure
      }
      throw new Error(detail);
    }
    return (await resp.json()) as ImageAnalyzeResponse;
  },
  analyzeFile: async (
    file: File,
    prompt = '',
    conversationId: number | null = null,
    signal?: AbortSignal,
  ): Promise<FileAnalyzeResponse> => {
    const form = new FormData();
    form.append('file', file);
    form.append('prompt', prompt);
    if (conversationId !== null) {
      form.append('conversation_id', String(conversationId));
    }
    const resp = await fetch('/files/analyze', {
      method: 'POST',
      body: form,
      signal,
    });
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const data = await resp.json();
        detail = data.detail || detail;
      } catch {
        // ignore parse failure
      }
      throw new Error(detail);
    }
    return (await resp.json()) as FileAnalyzeResponse;
  },
};
